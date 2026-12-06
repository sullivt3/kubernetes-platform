"""Archive integrity, extraction boundaries, source guards and reviewed access."""

import io
import json
import os
import tarfile
import uuid
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest

from app.core.errors import InvalidStateError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.secrets import get_secret_store
from app.modules.kubernetes import client as kc
from app.modules.kubernetes.service import KubernetesService
from app.modules.observability import engine, runtime, service
from tests.fake_kube import kubeconfig_text
from tests.fake_store import FakeStore


def tar_bytes(rows):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        for name, kind, value in rows:
            item = tarfile.TarInfo(name)
            item.uid, item.gid = os.getuid(), os.getgid()
            if kind == "link":
                item.type, item.linkname = tarfile.SYMTYPE, value
                tar.addfile(item)
            elif kind == "hardlink":
                item.type, item.linkname = tarfile.LNKTYPE, value
                tar.addfile(item)
            else:
                item.size = len(value)
                tar.addfile(item, io.BytesIO(value))
    stream.seek(0)
    return stream


def test_volume_roundtrip_content_modes_ownership_and_sqlite(tmp_path):
    import sqlite3

    source = tmp_path / "source"
    target = tmp_path / "target"
    source.mkdir()
    target.mkdir()
    (source / "positions").mkdir()
    (source / "positions" / "offset").write_bytes(b"position=123")
    (source / "positions" / "offset").chmod(0o640)
    (source / "alias").symlink_to("positions/offset")
    with sqlite3.connect(source / "grafana.db") as db:
        db.execute("CREATE TABLE dashboard (uid TEXT)")
        db.execute("INSERT INTO dashboard VALUES ('recovered-dashboard')")
    stream = io.BytesIO()
    runtime.export(source, stream)
    stream.seek(0)
    restored = runtime.restore(target, stream)
    assert restored["digest"] == runtime.entries(source)[0]["digest"]
    assert restored["sqlite_integrity"] == "ok" and restored["dashboards"] == 1
    assert (target / "positions/offset").stat().st_mode & 0o777 == 0o640
    assert (target / "alias").is_symlink()


@pytest.mark.parametrize(
    "rows",
    [
        [("../outside", "file", b"bad")],
        [("/absolute", "file", b"bad")],
        [("link", "link", "../outside")],
        [("link", "link", "/outside")],
        [("link", "link", "safe"), ("link/child", "file", b"bad")],
        [("a", "file", b"one"), ("a", "file", b"two")],
        [("a", "hardlink", "outside")],
        [(runtime.MANIFEST, "file", b"{}"), ("later", "file", b"bad")],
    ],
)
def test_untrusted_tar_paths_links_duplicates_and_order_are_refused(tmp_path, rows):
    with pytest.raises((ValueError, FileExistsError)):
        runtime.restore(tmp_path, tar_bytes(rows))
    assert not (tmp_path.parent / "outside").exists()


def test_restore_never_overwrites_existing_data(tmp_path):
    (tmp_path / "important").write_bytes(b"keep")
    with pytest.raises(ValueError, match="empty"):
        runtime.restore(tmp_path, tar_bytes([]))
    assert (tmp_path / "important").read_bytes() == b"keep"


def test_digest_catches_corruption_and_missing_manifest(tmp_path):
    rows = [
        ("value", "file", b"tampered"),
        (
            runtime.MANIFEST,
            "file",
            json.dumps(
                {
                    "digest": "wrong",
                    "files": 1,
                    "bytes": 8,
                    "root": [tmp_path.stat().st_mode & 0o7777, os.getuid(), os.getgid()],
                }
            ).encode(),
        ),
    ]
    with pytest.raises(ValueError, match="verification"):
        runtime.restore(tmp_path, tar_bytes(rows))


def test_export_refuses_escaping_links_and_special_files(tmp_path):
    (tmp_path / "escape").symlink_to("../outside")
    with pytest.raises(ValueError):
        runtime.export(tmp_path, io.BytesIO())
    (tmp_path / "escape").unlink()
    os.mkfifo(tmp_path / "pipe")
    with pytest.raises(ValueError):
        runtime.export(tmp_path, io.BytesIO())


def test_resume_uses_uid_template_annotation_and_resource_version(monkeypatch):
    original = {"metadata": {"name": "prom", "uid": "original"}, "spec": {"replicas": 1, "template": {"a": 1}}}
    plan = {"namespace": "monitoring", "components": {"prometheus": {"deployment": original}}}
    current = {
        "metadata": {
            "name": "prom",
            "uid": "original",
            "resourceVersion": "9",
            "annotations": {engine.MARKER: "owned"},
        },
        "spec": {"replicas": 0, "template": {"a": 1}},
    }
    changes = []
    fake = SimpleNamespace(get=lambda *_: current, patch=lambda *a: changes.append(a))
    monkeypatch.setattr(engine, "Kube", lambda *_: fake)
    engine.resume(SimpleNamespace(config="ignored"), plan, "owned")
    assert changes[0][-1][0] == {"op": "test", "path": "/metadata/resourceVersion", "value": "9"}
    current["metadata"]["uid"] = "replacement"
    with pytest.raises(InvalidStateError, match="manual attention"):
        engine.resume(SimpleNamespace(config="ignored"), plan, "owned")
    assert len(changes) == 1
    current["metadata"]["annotations"][engine.MARKER] = "other-owner"
    engine.resume(SimpleNamespace(config="ignored"), plan, "owned")
    assert len(changes) == 1


def test_interrupted_backup_cleans_helpers_before_guarded_resume(tmp_path, monkeypatch):
    token = str(uuid.uuid4())
    (tmp_path / ("working-" + token)).mkdir()
    calls = []
    monkeypatch.setattr(engine, "cleanup_helpers", lambda *_: calls.append("cleanup"))
    monkeypatch.setattr(engine, "resume", lambda *_: calls.append("resume"))
    with pytest.raises(InvalidStateError, match="Interrupted"):
        engine.backup(None, {"namespace": "monitoring"}, tmp_path, "recipient", token, {})
    assert calls == ["cleanup", "resume"]


def test_replacement_node_refused_before_creating_anything(tmp_path):
    k = SimpleNamespace(get=lambda *_: {"metadata": {"uid": "source-node"}})
    with pytest.raises(ValidationFailedError, match="replacement"):
        engine.restore(
            k, {"components": {"prometheus": {"node_uid": "source-node"}}}, tmp_path, "new", "node", "standard", "token"
        )


def test_catalog_scope_integrity_and_source_independence(tmp_path):
    oid, pid, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    principal = SimpleNamespace(organization_id=oid, project_id=pid)
    bid = str(uuid.uuid4())
    archive = tmp_path / (bid + ".age")
    archive.write_bytes(b"encrypted")
    row = {
        "id": bid,
        "organization_id": str(oid),
        "project_id": str(pid),
        "cluster_id": "deleted-source",
        "data_at": "2026-12-01T00:00:00+00:00",
        "sha256": engine.file_hash(archive),
    }
    engine.atomic(tmp_path / (bid + ".json"), row)
    assert service.selected(tmp_path, principal, bid)["cluster_id"] == "deleted-source"
    assert service.catalog(tmp_path, SimpleNamespace(organization_id=other, project_id=pid)) == []
    assert service.catalog(tmp_path, SimpleNamespace(organization_id=oid, project_id=None)) == []
    archive.write_bytes(b"changed")
    with pytest.raises(InvalidStateError, match="changed"):
        service.selected(tmp_path, principal, bid)


def test_repository_requires_private_permissions_and_explicit_configuration(tmp_path, monkeypatch):
    monkeypatch.setattr(
        service, "get_settings", lambda: SimpleNamespace(observability_directory=None, observability_recipient=None)
    )
    with pytest.raises(InvalidStateError, match="Configure"):
        service.configured()
    tmp_path.chmod(0o755)
    monkeypatch.setattr(
        service,
        "get_settings",
        lambda: SimpleNamespace(observability_directory=str(tmp_path), observability_recipient="age-public"),
    )
    with pytest.raises(InvalidStateError, match="private"):
        service.configured()


@pytest.fixture
def setup(client, session, principal, monkeypatch, tmp_path):
    fake = FakeStore()
    kc.set_client_factory(fake.factory)
    response = client.post("/api/v1/clusters/import", json={"name": "recovery-test", "kubeconfig": kubeconfig_text()})
    assert response.status_code == 202
    cid = uuid.UUID(response.json()["cluster_id"])
    tmp_path.chmod(0o700)
    settings = SimpleNamespace(
        observability_directory=str(tmp_path), observability_recipient="age-public", observability_identity_file=None
    )
    monkeypatch.setattr(service, "get_settings", lambda: settings)
    yield client, session, principal, KubernetesService(session, get_secret_store(), None), cid
    kc.set_client_factory(None)


def test_admin_scoped_review_encryption_and_confirmation(setup, monkeypatch):
    client, session, principal, svc, cid = setup

    @contextmanager
    def fake_kube(*_, **__):
        yield None

    monkeypatch.setattr(service, "kube", fake_kube)
    plan = {
        "namespace": "monitoring",
        "components": {},
        "objects": [{"kind": "Secret", "metadata": {"name": "credentials"}, "data": {"password": "private-value"}}],
    }
    monkeypatch.setattr(engine, "inventory", lambda *_: plan)
    body = service.RecoveryInput(namespace="monitoring", off_host_confirmed=True)
    reviewed = service.review(svc, principal, cid, body)
    assert "private-value" not in json.dumps(reviewed, default=str)
    from app.modules.kubernetes.custom_resource_models import CustomResourceReview

    row = session.get(CustomResourceReview, reviewed["id"])
    assert b"private-value" not in row.ciphertext
    base = f"/api/v1/clusters/{cid}/observability-recovery"
    assert client.post(base + f"/reviews/{row.id}/approve", json={"confirm": "wrong"}).status_code == 428
    with pytest.raises(PermissionDeniedError):
        service.review(svc, replace(principal, roles=frozenset({"operator"})), cid, body)
    with pytest.raises(ValidationFailedError, match="Confirm"):
        service.review(svc, principal, cid, service.RecoveryInput())


def test_real_age_roundtrip_and_tamper_rejection(tmp_path):
    import shutil

    if not shutil.which("age") or not shutil.which("age-keygen"):
        pytest.skip("age tools are required for encrypted archive integration")
    identity = tmp_path / "identity"
    engine.run(["age-keygen", "-o", str(identity)])
    recipient = engine.run(["age-keygen", "-y", str(identity)]).decode().strip()
    source = tmp_path / "source"
    source.mkdir()
    (source / "data").write_text("private recovery sentinel")
    transfers = {}
    for component in engine.COMPONENTS:
        archive = tmp_path / (component + ".tar")
        with archive.open("wb") as output:
            runtime.export(source, output)
        transfers[component] = {"archive_sha256": engine.file_hash(archive)}
    bundle = {"schema": 1, "components": {key: {} for key in engine.COMPONENTS}, "transfers": transfers}
    (tmp_path / "bundle.json").write_text(json.dumps(bundle))
    with tarfile.open(tmp_path / "bundle.tar", "w") as tar:
        for name in ["bundle.json", *[c + ".tar" for c in engine.COMPONENTS]]:
            tar.add(tmp_path / name, arcname=name)
    encrypted = tmp_path / "backup.age"
    with (tmp_path / "bundle.tar").open("rb") as incoming, encrypted.open("wb") as output:
        engine.run(["age", "-r", recipient], stdin=incoming, stdout=output)
    assert b"private recovery sentinel" not in encrypted.read_bytes()
    restored = tmp_path / "restored"
    restored.mkdir()
    assert engine.unpack(encrypted, identity, restored)["transfers"] == transfers
    data = bytearray(encrypted.read_bytes())
    data[-1] ^= 1
    encrypted.write_bytes(data)
    with pytest.raises(InvalidStateError, match="withheld"):
        engine.unpack(encrypted, identity, restored)


def test_retention_review_protects_two_newest_points(setup):
    from datetime import UTC, datetime

    _client, _session, principal, svc, cid = setup
    root, _ = service.configured()
    ids = []
    for date in ["2020-01-01T00:00:00+00:00", "2020-02-01T00:00:00+00:00", datetime.now(UTC).isoformat()]:
        bid = str(uuid.uuid4())
        ids.append(bid)
        (root / (bid + ".age")).write_bytes(b"encrypted")
        engine.atomic(
            root / (bid + ".json"),
            {
                "id": bid,
                "cluster_id": str(cid),
                "organization_id": str(principal.organization_id),
                "project_id": None,
                "data_at": date,
                "sha256": "unused",
            },
        )
    reviewed = service.review(svc, principal, cid, service.RecoveryInput(action="retention"))
    assert reviewed["expired_ids"] == [ids[0]]
    assert ids[1] not in reviewed["expired_ids"]


def inventory_fixture():
    import copy

    ns = "monitoring"
    objects = {
        key: []
        for key in [
            "deployments",
            "pods",
            "nodes",
            "configmaps",
            "secrets",
            "services",
            "serviceaccounts",
            "roles",
            "rolebindings",
            "clusterrolebindings",
            "statefulsets",
            "cronjobs",
            "jobs",
            "networkpolicies",
            "resourcequotas",
            "limitranges",
            "daemonsets",
            "pvc",
            "pv",
        ]
    }
    objects["namespace"] = [{"metadata": {"name": ns, "uid": "namespace", "labels": {"team": "monitoring"}}}]
    objects["nodes"] = [{"metadata": {"name": "source-node", "uid": "source-node-uid"}}]
    config = {
        "schema_config": {},
        "auth_enabled": False,
        "common": {"storage": {"filesystem": {"chunks_directory": "/var/loki/chunks"}}},
        "ingester": {"wal": {"enabled": True, "dir": "/var/loki/wal", "flush_on_shutdown": True}},
    }
    objects["configmaps"] = [
        {
            "metadata": {"name": "configuration"},
            "data": {"loki.yaml": json.dumps(config), "config.alloy": 'loki.source.kubernetes "pods" {}'},
        }
    ]
    for component, path in engine.COMPONENTS.items():
        args = (
            ["--storage.tsdb.path=/prometheus"]
            if component == "prometheus"
            else ["--storage.path=/var/lib/alloy"]
            if component == "alloy"
            else []
        )
        container = {
            "name": component,
            "image": "example/monitor:test",
            "args": args,
            "volumeMounts": [{"name": "data", "mountPath": path}],
        }
        objects["deployments"].append(
            {
                "metadata": {"name": component, "uid": component + "-deployment"},
                "spec": {
                    "replicas": 1,
                    "template": {
                        "metadata": {"labels": {"app": component}},
                        "spec": {
                            "containers": [container],
                            "volumes": [{"name": "data", "persistentVolumeClaim": {"claimName": component}}],
                        },
                    },
                },
            }
        )
        objects["pods"].append(
            {
                "metadata": {"name": component},
                "spec": {
                    "nodeName": "source-node",
                    "volumes": [{"name": "data", "persistentVolumeClaim": {"claimName": component}}],
                },
                "status": {
                    "phase": "Running",
                    "containerStatuses": [{"name": component, "imageID": "example/monitor@sha256:" + "a" * 64}],
                },
            }
        )
        objects["pvc"].append(
            {
                "metadata": {"name": component, "uid": component + "-claim"},
                "spec": {"volumeName": component},
                "status": {"phase": "Bound"},
            }
        )
        objects["pv"].append({"metadata": {"name": component, "uid": component + "-volume"}})
    aliases = {"deployment": "deployments", "node": "nodes"}

    def get(resource, name=None, namespace=None):
        rows = objects[aliases.get(resource, resource)]
        return copy.deepcopy(next(r for r in rows if r["metadata"]["name"] == name) if name else rows)

    return SimpleNamespace(get=get), objects


def test_inventory_preserves_labels_and_pins_running_images():
    k, _ = inventory_fixture()
    plan = engine.inventory(k, "monitoring", {c: c for c in engine.COMPONENTS})
    assert plan["namespace_labels"] == {"team": "monitoring"}
    assert all(p["image"] == "example/monitor@sha256:" + "a" * 64 for p in plan["components"].values())


@pytest.mark.parametrize(
    "condition",
    [
        "volatile-wal",
        "external-db",
        "wrong-tsdb",
        "policy",
        "extra-writer",
        "unpinned-image",
        "pending-volume",
        "privilege",
    ],
)
def test_inventory_refuses_incomplete_or_unsafe_layouts(condition):
    import copy

    k, objects = inventory_fixture()
    if condition == "volatile-wal":
        config = json.loads(objects["configmaps"][0]["data"]["loki.yaml"])
        config["ingester"]["wal"]["dir"] = "/tmp/wal"
        objects["configmaps"][0]["data"]["loki.yaml"] = json.dumps(config)
    elif condition == "external-db":
        objects["deployments"][2]["spec"]["template"]["spec"]["containers"][0]["env"] = [
            {"name": "GF_DATABASE_TYPE", "value": "postgres"}
        ]
    elif condition == "wrong-tsdb":
        objects["deployments"][0]["spec"]["template"]["spec"]["containers"][0]["args"] = ["--storage.tsdb.path=/tmp"]
    elif condition == "policy":
        objects["networkpolicies"] = [{"metadata": {"name": "isolation"}}]
    elif condition == "extra-writer":
        objects["pods"].append(copy.deepcopy(objects["pods"][0]))
    elif condition == "unpinned-image":
        objects["pods"][0]["status"]["containerStatuses"][0]["imageID"] = "latest"
    elif condition == "pending-volume":
        objects["pvc"][0]["status"]["phase"] = "Pending"
    else:
        objects["deployments"][0]["spec"]["template"]["spec"]["hostNetwork"] = True
    with pytest.raises(ValidationFailedError):
        engine.inventory(k, "monitoring", {c: c for c in engine.COMPONENTS})


def test_backup_preconditions_bind_volume_and_configuration_identity():
    k, objects = inventory_fixture()
    plan = engine.inventory(k, "monitoring", {c: c for c in engine.COMPONENTS})
    engine.unchanged(k, plan)
    objects["pvc"][0]["metadata"]["uid"] = "replacement"
    with pytest.raises(InvalidStateError, match="volume changed"):
        engine.unchanged(k, plan)
    objects["pvc"][0]["metadata"]["uid"] = plan["components"]["prometheus"]["pvc"]["metadata"]["uid"]
    objects["configmaps"][0]["data"]["extra"] = "changed"
    with pytest.raises(InvalidStateError, match="configuration changed"):
        engine.unchanged(k, plan)


def test_replacement_namespace_keeps_source_security_labels():
    obj = engine.namespace_manifest(
        {
            "namespace_labels": {
                "pod-security.kubernetes.io/enforce": "baseline",
                "kubernetes.io/metadata.name": "old",
                engine.MARKER: "old-owner",
            }
        },
        "new",
        "new-owner",
    )
    assert obj["metadata"]["labels"] == {"pod-security.kubernetes.io/enforce": "baseline", engine.MARKER: "new-owner"}
    assert obj["metadata"]["name"] == "new"


def test_offline_restore_disables_downloads_without_removing_admin_secret():
    container = {
        "env": [
            {"name": "GF_SECURITY_ADMIN_PASSWORD", "valueFrom": {"secretKeyRef": {"name": "admin", "key": "password"}}},
            {"name": "GF_PLUGINS_PREINSTALL_DISABLED", "value": "false"},
        ]
    }
    engine.offline_environment(container)
    values = {e["name"]: e for e in container["env"]}
    assert values["GF_PLUGINS_PREINSTALL_DISABLED"]["value"] == "true"
    assert values["GF_PLUGINS_PUBLIC_KEY_RETRIEVAL_DISABLED"]["value"] == "true"
    assert values["GF_SECURITY_ADMIN_PASSWORD"]["valueFrom"]["secretKeyRef"]["name"] == "admin"
    assert len(container["env"]) == 6


def test_cold_backup_rechecks_pv_identity_and_refuses_new_writers():
    k, objects = inventory_fixture()
    plan = engine.inventory(k, "monitoring", {c: c for c in engine.COMPONENTS})
    engine.source_bindings(k, plan)
    objects["pv"][0]["metadata"]["uid"] = "replacement"
    with pytest.raises(InvalidStateError, match="PV changed"):
        engine.source_bindings(k, plan)
    with pytest.raises(InvalidStateError, match="Another Pod"):
        engine.no_other_writers(k, plan, "backup-owner")
    objects["pods"] = [
        {
            "metadata": {"name": "kp-recovery-helper", "labels": {engine.MARKER: "backup-owner"}},
            "spec": {
                "volumes": [{"name": "data", "persistentVolumeClaim": {"claimName": "prometheus", "readOnly": True}}]
            },
        }
    ]
    engine.no_other_writers(k, plan, "backup-owner")
    objects["pods"][0]["spec"]["volumes"][0]["persistentVolumeClaim"]["readOnly"] = False
    with pytest.raises(InvalidStateError):
        engine.no_other_writers(k, plan, "backup-owner")


@pytest.mark.parametrize("field", ["node", "storage_class"])
@pytest.mark.parametrize("value", ["--kubeconfig=/private/file", "--raw=/api", "bad name"])
def test_recovery_targets_cannot_inject_tool_flags(field, value):
    with pytest.raises(ValueError):
        service.RecoveryInput(**{field: value})


def test_replacement_placement_uses_scheduler_and_exact_node_identity():
    terms = engine.placement("replacement.example")
    match = terms["nodeAffinity"]["requiredDuringSchedulingIgnoredDuringExecution"]["nodeSelectorTerms"][0][
        "matchFields"
    ][0]
    assert match == {"key": "metadata.name", "operator": "In", "values": ["replacement.example"]}


def test_live_sqlite_verification_checks_preserved_dashboard_uids(tmp_path):
    import sqlite3

    with sqlite3.connect(tmp_path / "grafana.db") as connection:
        connection.execute("CREATE TABLE dashboard (uid TEXT)")
        connection.executemany("INSERT INTO dashboard VALUES (?)", [("original",), ("new",)])
    report = runtime.sqlite_report(tmp_path, ["original"])
    assert report == {"sqlite_integrity": "ok", "dashboards": 2, "expected_dashboards_present": True}
    with pytest.raises(ValueError, match="dashboards differ"):
        runtime.sqlite_report(tmp_path, ["missing"])


def test_retained_verification_refuses_unowned_namespace():
    k = SimpleNamespace(get=lambda *_: {"metadata": {"uid": "namespace", "labels": {engine.MARKER: "someone-else"}}})
    with pytest.raises(InvalidStateError, match="not owned"):
        engine.retained_identity(k, {}, "monitoring", "node", "original-owner")


def test_verification_requires_scoped_original_restore_review(setup):
    _client, _session, principal, svc, cid = setup
    with pytest.raises(NotFoundError):
        service.review(
            svc,
            principal,
            cid,
            service.RecoveryInput(action="verify", restore_review_id=uuid.uuid4(), backup_id=uuid.uuid4()),
        )


def test_modern_grafana_resource_store_dashboard_verification(tmp_path):
    import sqlite3

    with sqlite3.connect(tmp_path / "grafana.db") as connection:
        connection.execute('CREATE TABLE resource ("group" TEXT, resource TEXT, name TEXT)')
        connection.executemany(
            "INSERT INTO resource VALUES (?,?,?)",
            [
                ("dashboard.grafana.app", "dashboards", "nodes"),
                ("dashboard.grafana.app", "dashboards", "pods"),
                ("secret.grafana.app", "securevalues", "private"),
            ],
        )
    assert runtime.sqlite_report(tmp_path, ["nodes", "pods"])["dashboards"] == 2
    with pytest.raises(ValueError, match="dashboards differ"):
        runtime.sqlite_report(tmp_path, ["missing"])


def test_helper_process_exits_cleanly_on_sigterm():
    import subprocess
    import sys

    process = subprocess.Popen([sys.executable, "-c", engine.helper_program()], stdout=subprocess.PIPE)
    try:
        assert process.stdout.readline().strip() == b"kplatform recovery helper ready"
        process.terminate()
        assert process.wait(timeout=3) == 0
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def test_retained_probe_uses_recent_logs_instead_of_whole_outage_window(monkeypatch):
    import time
    import urllib.request
    from urllib.parse import parse_qs, urlsplit

    calls = []

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.close()

    class Opener:
        def open(self, url, timeout):
            calls.append(url)
            parsed = urlsplit(url)
            params = parse_qs(parsed.query)
            if parsed.path == "/-/ready":
                return Response(b"ready")
            if parsed.path == "/api/health":
                return Response(b'{"database":"ok"}')
            if parsed.path == "/api/v1/query":
                value = "10000" if params["query"] == ["timestamp(up)"] else "1"
                data = {"status": "success", "data": {"result": [{"metric": {"job": "self"}, "value": [100, value]}]}}
            else:
                data = {
                    "status": "success",
                    "data": {"result": [{"stream": {"namespace": "source"}, "values": [["100", "line"]]}]},
                }
            return Response(json.dumps(data).encode())

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_: Opener())
    monkeypatch.setattr(time, "time", lambda: 10000)
    monkeypatch.setattr(time, "time_ns", lambda: 10000 * 10**9)
    capture = runtime.probe(
        {
            "endpoints": {key: "http://" + key for key in engine.COMPONENTS},
            "point": 100,
            "selector": '{namespace="source"}',
        }
    )
    result = runtime.probe({**capture, "target_namespace": "replacement", "collection_since": 200})
    assert result["fresh_logs"] and result["fresh_collection"]
    fresh = next(parse_qs(urlsplit(url).query) for url in calls if "replacement" in url)
    assert int(fresh["start"][0]) == 9700 * 10**9


def test_recovery_service_probes_bind_ownership_routing_and_cluster_ip():
    obj = {
        "metadata": {"uid": "service-uid", "labels": {engine.MARKER: "owner"}},
        "spec": {"clusterIP": "10.96.0.20", "selector": {"app": "prometheus"}, "ports": [{"port": 9090}]},
    }
    k = SimpleNamespace(get=lambda *_: obj)
    bundle = {
        "probes": {"endpoints": {"prometheus": "http://prometheus:9090"}},
        "components": {
            "prometheus": {"deployment": {"spec": {"template": {"metadata": {"labels": {"app": "prometheus"}}}}}}
        },
    }
    endpoints, identities = engine.resolved_endpoints(k, bundle, "monitoring", "owner")
    assert endpoints == {"prometheus": "http://10.96.0.20:9090"}
    assert identities["prometheus"]["uid"] == "service-uid"
    obj["spec"]["selector"]["app"] = "another-workload"
    with pytest.raises(InvalidStateError, match="routing differs"):
        engine.resolved_endpoints(k, bundle, "monitoring", "owner")


def test_probe_retry_is_read_only_and_permanent_failures_stop(monkeypatch):
    answers = iter([{"ok": False, "reason": "Service query unavailable"}, {"ok": True, "result": {"fresh_logs": True}}])
    calls = []

    def command(*args, **kwargs):
        calls.append(args)
        compile(args[-1], "<probe>", "exec")
        return json.dumps(next(answers)).encode()

    k = SimpleNamespace(check=lambda: None, command=command)
    monkeypatch.setattr(engine.time, "sleep", lambda _: None)
    assert engine.run_probes(k, "monitoring", "helper", {}) == {"fresh_logs": True}
    assert len(calls) == 2 and all(args[0] == "exec" for args in calls)
    k.command = lambda *_, **__: json.dumps(
        {"ok": False, "reason": "Historical recovery probe differs", "fault": "ValueError"}
    ).encode()
    with pytest.raises(InvalidStateError, match="Historical recovery probe differs"):
        engine.run_probes(k, "monitoring", "helper", {})


def test_retention_protects_each_namespace_independently():
    rows = [
        {"id": "a-new", "namespace": "a", "data_at": "2026-12-02"},
        {"id": "a-previous", "namespace": "a", "data_at": "2026-12-01"},
        {"id": "a-old", "namespace": "a", "data_at": "2026-11-01"},
        {"id": "b-only", "namespace": "b", "data_at": "2026-01-01"},
    ]
    assert service.protected_points(rows) == {"a-new", "a-previous", "b-only"}


@pytest.mark.parametrize(
    "resource",
    ["pods/exec", "pods/attach", "pods/portforward", "pods/proxy", "services/proxy", "secrets", "secrets/status", "*"],
)
def test_recovery_rejects_read_verb_access_to_sensitive_subresources(resource):
    assert not engine.declared_read_rules([{"apiGroups": [""], "resources": [resource], "verbs": ["get"]}])


def test_recovery_discloses_powerful_source_node_proxy_grants():
    rule = {"apiGroups": [""], "resources": ["nodes/proxy"], "verbs": ["get"]}
    assert engine.declared_read_rules([rule])
    summary = engine.rbac_summary(
        {"objects": [{"kind": "ClusterRole", "metadata": {"name": "monitoring"}, "rules": [rule]}]}
    )
    assert summary["node_proxy_access"]
    assert "command execution" in summary["rbac_notice"]
    assert summary["rbac"][0]["rules"] == [rule]


def recovery_profile_bundle():
    return {
        "objects": [],
        "data_at": engine.stamp(),
        "components": {
            name: {
                "node_uid": "source-node",
                "image": "registry/monitor@sha256:" + "a" * 64,
                "deployment": {
                    "metadata": {"name": name},
                    "spec": {
                        "template": {
                            "spec": {
                                "containers": [
                                    {
                                        "name": name,
                                        "image": "registry/monitor@sha256:" + "a" * 64,
                                        "resources": {
                                            "requests": {"cpu": "10m", "memory": "64Mi"},
                                            "limits": {"cpu": "1", "memory": "384Mi"},
                                        },
                                        "readinessProbe": {
                                            "httpGet": {"path": "/api/health", "port": "http"},
                                            "timeoutSeconds": 1,
                                        },
                                        "env": [{"name": "PRIVATE_VALUE", "value": "private-grafana-value"}],
                                    }
                                ]
                            }
                        }
                    },
                },
            }
            for name in engine.COMPONENTS
        },
    }


def recovery_capacity_kube(pods=None):
    node = {
        "metadata": {"uid": "replacement-node"},
        "status": {
            "conditions": [{"type": "Ready", "status": "True"}],
            "allocatable": {"cpu": "4", "memory": "8Gi", "pods": "110"},
        },
    }
    return SimpleNamespace(
        get=lambda resource, *_, **__: node if resource == "node" else {"metadata": {"uid": "storage-class"}},
        command=lambda *_, **__: json.dumps({"items": pods or []}).encode(),
        check=lambda: None,
        report=lambda *_: None,
        node=node,
    )


def test_reviewed_grafana_profile_is_narrow_copy_and_preserve_is_default():
    from app.modules.observability import planning

    bundle = recovery_profile_bundle()
    assert planning.apply(bundle, None) == bundle
    changed = planning.apply(bundle, planning.GrafanaSettings())
    before, after = planning.describe(bundle), planning.describe(changed)
    assert before["resources"]["limits"]["memory"] == "384Mi"
    assert after["resources"]["limits"] == {"cpu": "2000m", "memory": "1024Mi"}
    assert after["readiness_timeout_seconds"] == 5
    assert changed["components"]["prometheus"] == bundle["components"]["prometheus"]
    container = changed["components"]["grafana"]["deployment"]["spec"]["template"]["spec"]["containers"][0]
    assert (
        container["env"]
        == bundle["components"]["grafana"]["deployment"]["spec"]["template"]["spec"]["containers"][0]["env"]
    )
    assert "private-grafana-value" not in json.dumps(after)
    assert service.RecoveryInput(action="restore").grafana_settings is None


@pytest.mark.parametrize(
    "patch",
    [
        {"cpu_request_millicores": 3000},
        {"memory_request_mib": 2048},
        {"memory_limit_mib": 384},
        {"readiness_timeout_seconds": 0},
        {"readiness_timeout_seconds": 16},
        {"memory_limit_mib": "1024"},
        {"cpu_limit_millicores": True},
        {"image": "unreviewed"},
    ],
)
def test_grafana_profile_rejects_unsafe_or_ambiguous_values(patch):
    from pydantic import ValidationError

    from app.modules.observability.planning import GrafanaSettings

    with pytest.raises(ValidationError):
        GrafanaSettings.model_validate(patch)


def test_profile_cannot_be_applied_to_backup_or_weaken_a_custom_health_probe():
    from pydantic import ValidationError

    from app.modules.observability import planning

    with pytest.raises(ValidationError):
        service.RecoveryInput(grafana_settings=planning.GrafanaSettings())
    bundle = recovery_profile_bundle()
    bundle["components"]["grafana"]["deployment"]["spec"]["template"]["spec"]["containers"][0]["readinessProbe"] = {
        "tcpSocket": {"port": 3000}
    }
    with pytest.raises(ValidationFailedError, match="/api/health"):
        planning.apply(bundle, planning.GrafanaSettings())


def test_capacity_accounts_for_sidecar_init_overhead_and_pending_reservations():
    from app.modules.observability import planning

    spec = {
        "containers": [{"resources": {"requests": {"memory": "128Mi"}}}],
        "initContainers": [
            {"restartPolicy": "Always", "resources": {"requests": {"memory": "64Mi"}}},
            {"resources": {"requests": {"memory": "512Mi"}}},
        ],
        "overhead": {"memory": "32Mi"},
    }
    assert planning.pod_request(spec, "memory") == 608 * 1024**2
    k = recovery_capacity_kube([{"spec": spec, "status": {"phase": "Pending"}}])
    report = planning.capacity(k, planning.apply(recovery_profile_bundle(), planning.GrafanaSettings()), "target")
    assert report["existing_memory_requests_bytes"] == 608 * 1024**2
    assert report["existing_and_pending_pods"] == 1
    k.node["status"]["allocatable"]["memory"] = "2Gi"
    with pytest.raises(ValidationFailedError, match="memory"):
        planning.capacity(k, planning.apply(recovery_profile_bundle(), planning.GrafanaSettings()), "target")


@pytest.mark.parametrize("value", ["invalid", "-1Gi", "NaN", "Infinity", "1e9999", ""])
def test_admission_never_interprets_bad_quantities_as_free_capacity(value):
    from app.modules.observability import planning

    with pytest.raises(ValidationFailedError):
        planning.quantity(value)


def test_capacity_rejects_pressure_missing_inventory_and_pod_slot_exhaustion():
    from app.modules.observability import planning

    k = recovery_capacity_kube()
    bundle = recovery_profile_bundle()
    k.node["status"]["conditions"].append({"type": "MemoryPressure", "status": "True"})
    with pytest.raises(ValidationFailedError, match="pressure"):
        planning.capacity(k, bundle, "target")
    k.node["status"]["conditions"].pop()
    k.node["status"]["allocatable"]["pods"] = "4"
    with pytest.raises(ValidationFailedError, match="pod slots"):
        planning.capacity(k, bundle, "target")
    k.node["status"]["allocatable"]["pods"] = "110"
    k.command = lambda *_: b'{"items":[],"metadata":{"continue":"more"}}'
    with pytest.raises(ValidationFailedError, match="complete"):
        planning.capacity(k, bundle, "target")


def test_profile_and_capacity_are_visible_and_encrypted_review_is_frozen(setup, monkeypatch):
    from app.core.secrets import SealedSecret
    from app.modules.kubernetes.custom_resource_models import CustomResourceReview
    from app.modules.observability import planning

    _client, session, principal, svc, cid = setup
    service.get_settings().observability_identity_file = "private-identity"
    k = recovery_capacity_kube()
    old_get = k.get
    k.get = lambda resource, *a, **kw: [] if resource == "namespaces" else old_get(resource, *a, **kw)

    @contextmanager
    def fake_kube(*_, **__):
        yield k

    monkeypatch.setattr(service, "kube", fake_kube)
    bundle = recovery_profile_bundle()
    monkeypatch.setattr(engine, "unpack", lambda *_: bundle)
    monkeypatch.setattr(
        service,
        "selected",
        lambda *_: {"data_at": engine.stamp(), "sha256": "archive", "cluster_name": "source", "components": {}},
    )
    bundle["scope"] = {"organization_id": str(principal.organization_id), "project_id": None}
    body = service.RecoveryInput(
        action="restore",
        namespace="restored",
        node="target",
        storage_class="standard",
        backup_id=uuid.uuid4(),
        grafana_settings=planning.GrafanaSettings(),
    )
    summary = service.review(svc, principal, cid, body)
    assert summary["grafana_settings"]["archived"]["resources"]["limits"]["memory"] == "384Mi"
    assert summary["grafana_settings"]["effective"]["resources"]["limits"]["memory"] == "1024Mi"
    assert summary["capacity"]["node_uid"] == "replacement-node"
    assert "private-grafana-value" not in json.dumps(summary, default=str)
    row = session.get(CustomResourceReview, summary["id"])
    payload = json.loads(svc.secret_store.unseal(SealedSecret(row.key_id, row.ciphertext)))
    body.grafana_settings.memory_limit_mib = 4096
    assert payload["input"]["grafana_settings"]["memory_limit_mib"] == 1024
    assert payload["grafana_plan_sha256"] == engine.digest(
        planning.apply(bundle, planning.GrafanaSettings())["components"]["grafana"]["deployment"]
    )


def test_worker_rechecks_capacity_and_plan_before_any_restore_writes(setup, monkeypatch, tmp_path):
    import time

    from app.modules.observability import planning

    _client, _session, principal, _svc, _cid = setup
    bundle = recovery_profile_bundle()
    body = service.RecoveryInput(
        action="restore",
        node="target",
        storage_class="standard",
        backup_id=uuid.uuid4(),
        grafana_settings=planning.GrafanaSettings(),
    )
    payload = {
        "recovery_contract_version": 2,
        "node_uid": "replacement-node",
        "storage_class_uid": "storage-class",
        "grafana_plan_sha256": engine.digest(
            planning.apply(bundle, body.grafana_settings)["components"]["grafana"]["deployment"]
        ),
    }

    @contextmanager
    def fake_db():
        yield SimpleNamespace(get=lambda *_: None)

    results = []
    ctx = SimpleNamespace(
        db=fake_db,
        operation_id=uuid.uuid4(),
        organization_id=principal.organization_id,
        params=SimpleNamespace(review_id=uuid.uuid4()),
        set_result=results.append,
    )
    monkeypatch.setattr(service.tasks, "progress", lambda *_args, **_kw: None)
    monkeypatch.setattr(service, "selected", lambda *_: {})
    monkeypatch.setattr(engine, "unpack", lambda *_: bundle)
    writes = []
    monkeypatch.setattr(engine, "restore", lambda *_a, **_k: writes.append(True))
    k = recovery_capacity_kube()
    k.node["status"]["allocatable"]["memory"] = "1Gi"
    settings = SimpleNamespace(observability_identity_file="identity")
    with pytest.raises(ValidationFailedError, match="memory"):
        service.restore_operation(ctx, k, body, payload, tmp_path, settings, None, time.monotonic())
    assert writes == [] and results[-1]["status"] == "failed"
    k.node["status"]["allocatable"]["memory"] = "8Gi"
    payload["grafana_plan_sha256"] = "tampered"
    with pytest.raises(InvalidStateError, match="plan changed"):
        service.restore_operation(ctx, k, body, payload, tmp_path, settings, None, time.monotonic())
    assert writes == []
    payload["grafana_plan_sha256"] = engine.digest(
        planning.apply(bundle, body.grafana_settings)["components"]["grafana"]["deployment"]
    )
    snapshot = {"components": {"grafana": {"ready": False, "restarts": 0}}}
    monkeypatch.setattr(service.diagnostics, "collect", lambda *_: snapshot)

    def failed_restore(*_args, **_kwargs):
        k.on_wait()
        raise InvalidStateError("Recovery readiness timed out")

    monkeypatch.setattr(engine, "restore", failed_restore)
    with pytest.raises(InvalidStateError, match="timed out"):
        service.restore_operation(ctx, k, body, payload, tmp_path, settings, None, time.monotonic())
    assert results[-1]["diagnostics"] == snapshot


def test_recovery_budget_is_shared_and_expired_waits_never_call_predicate(monkeypatch):
    import time

    calls = []
    k = engine.Kube("unused")
    k.deadline = time.monotonic() - 1
    with pytest.raises(InvalidStateError, match="budget expired"):
        engine.wait(k, lambda: calls.append("predicate"), 1800)
    assert calls == []
    k.deadline = time.monotonic() + 3

    def run(args, **kw):
        assert 0 < kw["timeout"] <= 3
        assert args[3].startswith("--request-timeout=")
        calls.append(args)
        return b"{}"

    monkeypatch.setattr(engine, "run", run)
    k.command("get", "pods")
    assert len(calls) == 1


def test_diagnostics_omit_logs_specs_messages_and_other_namespaces():
    from app.modules.observability import diagnostics

    pod = {
        "metadata": {"uid": "owned", "name": "grafana-pod", "labels": {"app.kubernetes.io/name": "grafana"}},
        "status": {"containerStatuses": [{"state": {"waiting": {"reason": "PRIVATE_VALUE"}}, "restartCount": 2}]},
    }
    dep = {
        "metadata": {"name": "grafana"},
        "spec": {
            "selector": {"matchLabels": {"app.kubernetes.io/name": "grafana"}},
            "template": {"spec": {"containers": [{"name": "grafana"}]}},
        },
        "status": {"availableReplicas": 0},
    }
    event = {
        "involvedObject": {"uid": "owned"},
        "reason": "Unhealthy",
        "count": 4,
        "message": "timeout Authorization: PRIVATE_VALUE",
    }
    raw = {
        "pods": [
            {
                "podRef": {"uid": "other", "namespace": "other", "name": "PRIVATE_VALUE"},
                "containers": [{"name": "grafana", "PRIVATE_VALUE": True}],
            },
            {
                "podRef": {"uid": "owned", "namespace": "ours", "name": "grafana-pod"},
                "containers": [{"name": "grafana", "memory": {"workingSetBytes": 1024}}],
            },
        ]
    }
    k = SimpleNamespace(
        get=lambda resource, **_: {"pods": [pod], "deployments": [dep], "events": [event]}[resource],
        command=lambda *_, **__: json.dumps(raw).encode(),
    )
    report = diagnostics.collect(k, "ours", "node", {"grafana": "grafana"})
    assert "PRIVATE_VALUE" not in json.dumps(report)
    assert report["probe_failures"] == {"timeout": 4}
    assert report["components"]["grafana"]["restarts"] == 2
    assert report["grafana_metrics"]["working_set_bytes"] == 1024
    assert diagnostics.number(float("nan")) is None
    k.command = lambda *_, **__: (_ for _ in ()).throw(PermissionDeniedError("no proxy access"))
    assert not diagnostics.collect(k, "ours", "node", {"grafana": "grafana"})["metrics_available"]


def test_offline_restore_uses_same_validated_profile_and_admission(tmp_path, monkeypatch, capsys):
    from app.modules.observability import cli, planning

    bundle = recovery_profile_bundle()
    monkeypatch.setattr(engine, "unpack", lambda *_: bundle)
    admitted = []
    monkeypatch.setattr(
        planning, "capacity", lambda _k, plan, _node: admitted.append(planning.describe(plan)) or {"ok": True}
    )

    def restore(_k, plan, *_a, **_kw):
        assert planning.describe(plan)["resources"]["limits"]["memory"] == "1536Mi"
        assert _k.deadline is not None
        return {"status": "verified"}

    monkeypatch.setattr(engine, "restore", restore)
    monkeypatch.setattr(
        "sys.argv",
        [
            "recovery",
            "restore",
            "--archive",
            str(tmp_path / "archive"),
            "--identity",
            str(tmp_path / "identity"),
            "--kubeconfig",
            str(tmp_path / "config"),
            "--namespace",
            "new",
            "--node",
            "target",
            "--storage-class",
            "standard",
            "--confirm",
            "new",
            "--grafana-memory-limit-mib",
            "1536",
        ],
    )
    cli.main()
    result = json.loads(capsys.readouterr().out)
    assert result["grafana_settings"] == admitted[0]
    assert result["capacity"] == {"ok": True}
    assert planning.describe(bundle)["resources"]["limits"]["memory"] == "384Mi"
