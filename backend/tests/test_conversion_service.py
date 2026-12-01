"""Generated conversion semantics, security boundaries, and real persisted lifecycle."""

import copy
import json
import uuid
from pathlib import Path

import pytest
import yaml
from sqlalchemy import select

from app.core.errors import ValidationFailedError
from app.db.session import get_session_factory
from app.modules.conversion_runtime import server
from app.modules.kubernetes import conversion_service as cs
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.kubernetes.custom_resources import fingerprint
from tests.test_definition_lifecycle import DEF_PATH, env, installed  # noqa: F401

IMAGE = "docker.io/library/python@sha256:" + "a" * 64
SAMPLE = Path(__file__).resolve().parents[2] / "infrastructure/conversion/sample-crd.yaml"
MAPPING = {"message": "text", "count": "replicas"}


def definition():
    return yaml.safe_load(SAMPLE.read_text())


def contract():
    return cs.compile_contract(definition(), "v1alpha1", "v1", MAPPING)


def object_():
    return {
        "apiVersion": "conversion.example.com/v1alpha1",
        "kind": "Message",
        "metadata": {
            "uid": "keep",
            "name": "example",
            "namespace": "default",
            "resourceVersion": "7",
            "finalizers": ["keep.example.com/value"],
        },
        "spec": {"message": "hello", "count": 2},
    }


def test_lossless_bidirectional_conversion_and_identity():
    obj = object_()
    converted = server.convert(obj, "conversion.example.com/v1", contract())
    assert converted["spec"] == {"text": "hello", "replicas": 2}
    assert converted["metadata"] == obj["metadata"] and converted["metadata"] is not obj["metadata"]
    assert server.convert(converted, obj["apiVersion"], contract()) == obj
    assert server.convert(obj, obj["apiVersion"], contract()) == obj
    absent = object_()
    absent["spec"].pop("count")
    assert "replicas" not in server.convert(absent, "conversion.example.com/v1", contract())["spec"]


@pytest.mark.parametrize(
    "change", ["unknown", "required", "type", "enum", "extra_version", "lossy", "default", "nested", "preserve"]
)
def test_unsupported_inputs_fail_closed(change):
    doc = definition()
    if change == "unknown":
        obj = object_()
        obj["spec"]["unexpected"] = "sensitive"
        with pytest.raises(ValueError):
            server.convert(obj, "conversion.example.com/v1", contract())
        return
    if change == "type":
        obj = object_()
        obj["spec"]["count"] = True
        with pytest.raises(ValueError):
            server.convert(obj, "conversion.example.com/v1", contract())
        return
    schema = doc["spec"]["versions"][1]["schema"]["openAPIV3Schema"]["properties"]["spec"]
    if change == "required":
        schema["required"] = []
    elif change == "enum":
        schema["properties"]["text"]["enum"] = ["only"]
    elif change == "extra_version":
        doc["spec"]["versions"].append({**doc["spec"]["versions"][0], "name": "v2"})
    elif change == "default":
        schema["properties"]["replicas"]["default"] = 2
    elif change == "nested":
        schema["properties"]["text"] = {"type": "object"}
    elif change == "preserve":
        schema["x-kubernetes-preserve-unknown-fields"] = True
    mapping = {"message": "text"} if change == "lossy" else MAPPING
    with pytest.raises(ValidationFailedError):
        cs.compile_contract(doc, "v1alpha1", "v1", mapping)


@pytest.mark.parametrize("bad", [None, {}, {"kind": "ConversionReview"}, [], {"request": {"uid": "a", "objects": []}}])
def test_malformed_review_is_sanitized(bad):
    result = server.review(bad, contract())
    assert result["response"]["result"]["status"] == "Failure"
    assert "convertedObjects" not in result["response"]


def test_conversion_review_batch_atomicity_and_order():
    obj = object_()
    other = copy.deepcopy(obj)
    other["metadata"]["uid"] = "second"
    request = {
        "apiVersion": "apiextensions.k8s.io/v1",
        "kind": "ConversionReview",
        "request": {"uid": "request", "desiredAPIVersion": "conversion.example.com/v1", "objects": [obj, other]},
    }
    response = server.review(request, contract())["response"]
    assert response["uid"] == "request" and [o["metadata"]["uid"] for o in response["convertedObjects"]] == [
        "keep",
        "second",
    ]
    other["spec"]["count"] = "SECRET_TEST_ONLY"
    response = server.review(request, contract())["response"]
    assert response["result"]["status"] == "Failure" and "convertedObjects" not in response
    assert "SECRET_TEST_ONLY" not in json.dumps(response)
    with pytest.raises(ValueError):
        server.loads('{"duplicate":1,"duplicate":2}')
    with pytest.raises(ValueError):
        server.loads('{"value":NaN}')


@pytest.fixture
def generated(env, monkeypatch):
    _client, _base, store, _, _cluster_id = env
    live = installed(env)
    live["spec"]["versions"] = copy.deepcopy(definition()["spec"]["versions"])
    live["spec"]["group"] = "conversion.example.com"
    live["spec"]["names"]["kind"] = "Message"
    store.put_namespace("default")
    original = store.request

    def transport(method, path, *, body=None, params=None, **kwargs):
        params = params or {}
        payload = json.loads(body) if isinstance(body, bytes) else body
        if (
            (method == "POST" and path != "/api/v1/clusters/import")
            and payload
            and payload.get("kind") in {"ConfigMap", "Secret", "Deployment", "Service"}
        ):
            if params.get("dryRun") == "All":
                return store._ok(payload)
            response = original(method, path, body=body, params=params, **kwargs)
            if payload.get("kind") == "Deployment" and response[0] < 300:
                dep = store.objects[path + "/" + payload["metadata"]["name"]]
                dep["status"] = {
                    "observedGeneration": dep["metadata"]["generation"],
                    "replicas": payload["spec"]["replicas"],
                    "updatedReplicas": payload["spec"]["replicas"],
                    "availableReplicas": payload["spec"]["replicas"],
                }
                service_name = payload["metadata"]["name"]
                svc = store.objects[f"/api/v1/namespaces/default/services/{service_name}"]
                store.put(
                    {
                        "apiVersion": "discovery.k8s.io/v1",
                        "kind": "EndpointSlice",
                        "metadata": {
                            "name": "backend",
                            "namespace": "default",
                            "labels": {"kubernetes.io/service-name": service_name},
                            "ownerReferences": [{"uid": svc["metadata"]["uid"]}],
                        },
                        "ports": [{"name": "https", "port": 9443}],
                        "endpoints": [{"conditions": {"ready": True}, "addresses": ["10.0.0.1"]}],
                    }
                )
            return response
        if method == "PUT" and "/deployments/" in path:
            if params.get("dryRun") == "All":
                return store._ok(payload)
            payload["metadata"]["uid"] = store.objects[path]["metadata"]["uid"]
            result = store.put(payload)
            result["status"] = {
                "observedGeneration": result["metadata"]["generation"],
                "replicas": result["spec"]["replicas"],
                "updatedReplicas": result["spec"]["replicas"],
                "availableReplicas": result["spec"]["replicas"],
            }
            return store._ok(result)
        if method == "GET" and path.endswith(("/configmaps", "/secrets")):
            response = original(method, path, body=body, params=params, **kwargs)
            payload = json.loads(response[1])
            for item in payload.get("items", []):
                item.pop("apiVersion", None)
                item.pop("kind", None)
            return store._ok(payload)
        return original(method, path, body=body, params=params, **kwargs)

    monkeypatch.setattr(store, "request", transport)
    return env, live


def review(env, live, **extra):
    return env[0].post(
        env[1] + "/conversion-service-reviews",
        json={
            "name": live["metadata"]["name"],
            "expected_uid": live["metadata"]["uid"],
            "expected_hash": fingerprint(live),
            "service_name": "converter",
            "namespace": "default",
            "source_version": "v1alpha1",
            "target_version": "v1",
            "mapping": MAPPING,
            "image": IMAGE,
            **extra,
        },
    )


def execute(env, result):
    return env[0].post(
        env[1] + "/automation-run",
        json={"category": "conversion_service", "review_id": result["id"], "confirm": result["name"]},
    )


def test_review_install_scale_rotate_rollback_and_remove(generated, monkeypatch):
    env, live = generated
    before = copy.deepcopy(live)
    reviewed = review(env, live)
    assert reviewed.status_code == 200, reviewed.text
    assert not any(p == "/deployments/converter" for p in env[2].objects)
    assert "BEGIN" not in reviewed.text and "mapping" not in reviewed.json()
    source = env[0].post(env[1] + "/conversion-service-reviews/" + reviewed.json()["id"] + "/source/reveal")
    assert source.status_code == 200 and "PRIVATE KEY" not in source.text
    result = execute(env, reviewed.json())
    assert result.status_code == 202 and result.json()["status"] == "succeeded", result.text
    assert live == before
    first = reviewed.json()["id"]
    for action in ["scale", "rotate", "rollback"]:
        planned = review(
            env, live, action=action, replicas=1, rollback_review_id=first if action == "rollback" else None
        )
        assert planned.status_code == 200, planned.text
        result = execute(env, planned.json())
        assert result.json()["status"] == "succeeded", result.text
    removal = review(env, live, action="remove")
    assert removal.status_code == 200, removal.text
    result = execute(env, removal.json())
    assert result.json()["status"] == "succeeded", result.text
    assert "/apis/apps/v1/namespaces/default/deployments/converter" not in env[2].objects
    with get_session_factory()() as session:
        rows = list(
            session.scalars(
                select(CustomResourceReview).where(
                    CustomResourceReview.specification["category"].as_string() == cs.CATEGORY
                )
            )
        )
        assert all(
            b"PRIVATE KEY" not in r.ciphertext and "PRIVATE KEY" not in json.dumps(r.specification) for r in rows
        )


def test_reference_blocks_removal_and_drift_blocks_execution(generated):
    env, live = generated
    planned = review(env, live).json()
    assert execute(env, planned).json()["status"] == "succeeded"
    live["spec"]["conversion"] = {
        "strategy": "Webhook",
        "webhook": {"clientConfig": {"service": {"namespace": "default", "name": "converter"}}},
    }
    assert review(env, live, action="remove").status_code == 409
    live["spec"]["conversion"] = {"strategy": "None"}
    planned = review(env, live, action="scale").json()
    live["spec"]["versions"][0]["schema"]["openAPIV3Schema"]["properties"]["spec"]["description"] = "changed"
    assert execute(env, planned).json()["status"] == "failed"


def test_tls_server_protocol_and_certificate_renewal(tmp_path):
    import ssl
    import threading

    import urllib3
    from cryptography import x509

    tls = cs.certificates("default", "converter")
    renewed = cs.certificates("default", "converter", tls)
    assert tls["ca_pem"] == renewed["ca_pem"] and tls["tls.crt"] != renewed["tls.crt"]
    for name in ["tls.crt", "tls.key"]:
        (tmp_path / name).write_text(tls[name])
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(tmp_path / "tls.crt"), str(tmp_path / "tls.key"))
    http = server.Server(("127.0.0.1", 0), contract(), context)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    verified = ssl.create_default_context(cadata=tls["ca_pem"])
    pool = urllib3.HTTPSConnectionPool(
        "127.0.0.1",
        http.server_port,
        ssl_context=verified,
        server_hostname="converter.default.svc",
        assert_hostname="converter.default.svc",
        retries=False,
        timeout=5,
    )
    try:
        document = {
            "apiVersion": "apiextensions.k8s.io/v1",
            "kind": "ConversionReview",
            "request": {"uid": "tls", "desiredAPIVersion": "conversion.example.com/v1", "objects": [object_()]},
        }
        response = pool.request(
            "POST", "/convert?timeout=30s", body=json.dumps(document), headers={"Content-Type": "application/json"}
        )
        assert response.status == 200 and json.loads(response.data)["response"]["result"]["status"] == "Success"
        assert pool.request("POST", "/convert", body=b"{", headers={"Content-Type": "application/json"}).status == 400
        assert pool.request("GET", "/ready").status == 200
        assert (
            pool.request(
                "POST",
                "/convert",
                body="{}",
                headers={"Content-Type": "application/json", "Content-Length": str(server.MAX_BODY + 1)},
            ).status
            == 400
        )
        ca = x509.load_pem_x509_certificate(tls["ca_pem"].encode())
        leaf = x509.load_pem_x509_certificate(tls["tls.crt"].encode())
        assert leaf.issuer == ca.subject
    finally:
        pool.close()
        http.shutdown()
        http.server_close()
        thread.join(timeout=2)


def test_optional_spec_absence_and_bounded_batch():
    obj = object_()
    obj.pop("spec")
    assert "spec" not in server.convert(obj, "conversion.example.com/v1", contract())
    request = {
        "apiVersion": "apiextensions.k8s.io/v1",
        "kind": "ConversionReview",
        "request": {"uid": "batch", "desiredAPIVersion": "conversion.example.com/v1", "objects": [object_()] * 101},
    }
    assert server.review(request, contract())["response"]["result"]["status"] == "Failure"


@pytest.mark.parametrize("case", ["permission", "expiry", "cancel", "namespace", "definition"])
def test_queued_authority_and_identity_guards(generated, monkeypatch, executor, recording_dispatcher, case):
    from datetime import UTC, datetime, timedelta

    from app.api import deps
    from app.modules.organizations.models import User
    from app.orchestration.models import Operation

    env, live = generated
    planned = review(env, live).json()
    monkeypatch.setattr(deps, "get_dispatcher", lambda: recording_dispatcher)
    response = execute(env, planned)
    assert response.status_code == 202
    op_id = uuid.UUID(response.json()["id"])
    with get_session_factory()() as session:
        operation = session.get(Operation, op_id)
        if case == "permission":
            session.get(User, operation.requested_by_id).is_active = False
        elif case == "expiry":
            session.get(CustomResourceReview, uuid.UUID(planned["id"])).expires_at = datetime.now(UTC) - timedelta(
                seconds=1
            )
        elif case == "cancel":
            operation.cancel_requested_at = datetime.now(UTC)
        session.commit()
    if case == "namespace":
        env[2].objects["/api/v1/namespaces/default"]["metadata"]["uid"] = "new-namespace"
    if case == "definition":
        live["metadata"]["uid"] = "new-definition"
    executor.execute(op_id)
    with get_session_factory()() as session:
        assert session.get(Operation, op_id).status.value == ("cancelled" if case == "cancel" else "failed")
    assert "/apis/apps/v1/namespaces/default/deployments/converter" not in env[2].objects


@pytest.mark.parametrize("absent", [False, True])
def test_lost_create_acknowledgement_never_duplicates_resources(generated, monkeypatch, absent):
    env, live = generated
    planned = review(env, live).json()
    transport = env[2].request
    written = []

    def lose(method, path, **kwargs):
        response = transport(method, path, **kwargs)
        if method == "POST" and path.endswith("/configmaps") and not kwargs.get("params", {}).get("dryRun"):
            written.append(path)
            if len(written) == 1:
                raise ConnectionError("Test-only lost acknowledgement")
        return response

    monkeypatch.setattr(env[2], "request", lose)
    result = execute(env, planned)
    assert result.json()["status"] == "failed"
    if absent:
        for path in list(env[2].objects):
            if "/configmaps/converter-" in path:
                env[2].objects.pop(path)
    retry = env[0].post("/api/v1/operations/" + result.json()["id"] + "/retry")
    assert retry.json()["status"] == ("failed" if absent else "succeeded"), retry.text
    assert len(written) == 1


def test_admission_cannot_inject_privilege_or_sidecars():
    from types import SimpleNamespace

    body = cs.ServiceInput(
        name="messages.conversion.example.com", expected_uid="uid", expected_hash="a" * 64, service_name="converter"
    )
    doc = definition()
    doc["metadata"]["uid"] = "uid"
    _, _, dep, _ = cs.manifests(
        SimpleNamespace(id="cluster"), doc, body, "review", contract(), {"tls.crt": "test", "tls.key": "test"}
    )
    changed = copy.deepcopy(dep)
    changed["spec"]["template"]["spec"]["hostNetwork"] = True
    with pytest.raises(Exception, match="Admission changes"):
        cs.check_defaults(changed, dep)
    changed = copy.deepcopy(dep)
    changed["spec"]["template"]["spec"]["containers"].append({"name": "injected", "image": "untrusted"})
    with pytest.raises(ValueError):
        cs.check_defaults(changed, dep)


def test_interrupted_install_has_reviewed_cleanup(generated, monkeypatch):
    env, live = generated
    original = cs.write_item

    def interrupt(ctx, key, *args, **kwargs):
        if key == "asset_1":
            raise ConnectionError("Test-only interruption before remaining resources")
        return original(ctx, key, *args, **kwargs)

    monkeypatch.setattr(cs, "write_item", interrupt)
    planned = review(env, live).json()
    assert execute(env, planned).json()["status"] == "failed"
    assert any("/configmaps/converter-" in path for path in env[2].objects)
    assert "/apis/apps/v1/namespaces/default/deployments/converter" not in env[2].objects
    cleanup = review(env, live, action="remove", cleanup_review_id=planned["id"])
    assert cleanup.status_code == 200, cleanup.text
    assert execute(env, cleanup.json()).json()["status"] == "succeeded"
    assert not any("/configmaps/converter-" in path for path in env[2].objects)


def test_orphan_inventory_and_guarded_removal(generated):
    env, live = generated
    planned = review(env, live).json()
    assert execute(env, planned).json()["status"] == "succeeded"
    response = env[0].get(env[1] + "/conversion-services")
    assert response.status_code == 200, response.text
    assert response.json()["items"][0]["orphaned"] is False
    env[2].objects.pop(DEF_PATH)
    response = env[0].get(env[1] + "/conversion-services")
    assert response.json()["items"][0]["orphaned"] is True
    cleanup = review(env, live, action="remove", orphan_cleanup=True)
    assert cleanup.status_code == 200, cleanup.text
    assert execute(env, cleanup.json()).json()["status"] == "succeeded"
    assert env[0].get(env[1] + "/conversion-services").json()["items"] == []


def test_provisional_service_ip_is_never_reused_as_creation_input(generated, monkeypatch):
    env, live = generated
    transport = env[2].request

    def allocator(method, path, *, body=None, params=None, **kwargs):
        params = params or {}
        data = json.loads(body) if isinstance(body, bytes) else body
        if method == "POST" and data and data.get("kind") == "Service":
            assert "clusterIP" not in data["spec"] and "clusterIPs" not in data["spec"]
            response = transport(method, path, body=body, params=params, **kwargs)
            result = json.loads(response[1])
            address = "192.0.2.1" if params.get("dryRun") else "10.96.1.12"
            result["spec"].update(clusterIP=address, clusterIPs=[address])
            if not params.get("dryRun"):
                env[2].objects[path + "/" + result["metadata"]["name"]]["spec"].update(
                    clusterIP=address, clusterIPs=[address]
                )
            return env[2]._ok(result)
        return transport(method, path, body=body, params=params, **kwargs)

    monkeypatch.setattr(env[2], "request", allocator)
    planned = review(env, live)
    assert planned.status_code == 200, planned.text
    result = execute(env, planned.json())
    assert result.json()["status"] == "succeeded", result.text


@pytest.mark.parametrize("kind", ["deployment", "service", "configmap", "secret"])
def test_later_reviews_refuse_same_content_replacements(generated, kind):
    env, live = generated
    planned = review(env, live).json()
    assert execute(env, planned).json()["status"] == "succeeded"
    root = {
        "deployment": "/apis/apps/v1/namespaces/default/deployments/converter",
        "service": "/api/v1/namespaces/default/services/converter",
    }
    path = root.get(kind)
    if path is None:
        path = next(
            p
            for p in env[2].objects
            if ("/configmaps/converter-" if kind == "configmap" else "/secrets/converter-") in p
        )
    env[2].objects[path]["metadata"]["uid"] = "replaced-same-content"
    assert review(env, live, action="scale").status_code == 409


@pytest.mark.parametrize("resource", ["services", "deployments"])
def test_unacknowledged_partial_service_or_deployment_has_explicit_cleanup(generated, monkeypatch, resource):
    env, live = generated
    transport = env[2].request
    lost = False

    def interrupt(method, path, **kwargs):
        nonlocal lost
        result = transport(method, path, **kwargs)
        if (
            not lost
            and method == "POST"
            and path.endswith("/" + resource)
            and not kwargs.get("params", {}).get("dryRun")
        ):
            lost = True
            raise ConnectionError("Test-only lost create response")
        return result

    monkeypatch.setattr(env[2], "request", interrupt)
    planned = review(env, live).json()
    assert execute(env, planned).json()["status"] == "failed"
    cleanup = review(env, live, action="remove", cleanup_review_id=planned["id"])
    assert cleanup.status_code == 200, cleanup.text
    assert execute(env, cleanup.json()).json()["status"] == "succeeded"
    assert "/apis/apps/v1/namespaces/default/deployments/converter" not in env[2].objects
    assert "/api/v1/namespaces/default/services/converter" not in env[2].objects
