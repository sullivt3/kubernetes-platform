"""Real pinned tools and Git object extraction; no renderer network/credentials."""

import subprocess

import pytest

from app.core.errors import InvalidStateError
from app.modules.gitops import rendering
from app.modules.gitops.source import Configuration, GitSource


@pytest.fixture
def repository(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(root)], check=True, capture_output=True)
    return root


def fetch(repository, monkeypatch, renderer, path=".", **options):
    for args in [
        ["add", "."],
        [
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.test",
            "commit",
            "-m",
            "fixture",
        ],
    ]:
        subprocess.run(["git", "-C", str(repository), *args], check=True, capture_output=True)
    source = GitSource(
        Configuration(url="https://example.test/repo", namespace="default", renderer=renderer, path=path, **options)
    )
    source.run(["init", "--bare", "."])
    run = source.run

    def local(args, *positional, **kwargs):
        if args[0] == "fetch":
            args = ["-c", "protocol.file.allow=always", "fetch", str(repository), "main"]
        if kwargs.get("binary"):
            assert not any(
                key.startswith("GIT_CONFIG_") or key in {"KPLATFORM_GIT_SSH_TOKEN", "SSH_AUTH_SOCK"}
                for key in kwargs["environment"]
            )
        return run(args, *positional, **kwargs)

    monkeypatch.setattr(source, "run", local)
    try:
        return source.fetch()
    finally:
        source.temp.cleanup()


def chart(root):
    (root / "templates").mkdir()
    (root / "Chart.yaml").write_text("apiVersion: v2\nname: fixture\nversion: 1.0.0\n")
    (root / "values.yaml").write_text("message: default\n")
    (root / "templates/config.yaml").write_text(
        "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: {{ .Release.Name }}\n"
        "  namespace: {{ .Release.Namespace }}\ndata:\n  message: {{ .Values.message | quote }}\n"
    )


def test_real_helm_values_are_rendered_from_pinned_files(repository, monkeypatch):
    chart(repository)
    (repository / "production.yaml").write_text('message: "private-value-fixture"\n')
    commit, objects = fetch(repository, monkeypatch, "helm", release_name="example", values_files=["production.yaml"])
    assert len(commit) == 40
    assert objects[0]["metadata"] == {"name": "example", "namespace": "default"}
    assert objects[0]["data"]["message"] == "private-value-fixture"


def test_real_kustomize_overlay_and_local_base(repository, monkeypatch):
    (repository / "base").mkdir()
    (repository / "overlay").mkdir()
    (repository / "base/kustomization.yaml").write_text("resources:\n- config.yaml\n")
    (repository / "base/config.yaml").write_text(
        "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: proof\ndata:\n  message: one\n"
    )
    (repository / "overlay/kustomization.yaml").write_text(
        "resources:\n- ../base\nnamePrefix: rendered-\nnamespace: default\n"
    )
    _, objects = fetch(repository, monkeypatch, "kustomize", path="overlay")
    assert objects[0]["metadata"]["name"] == "rendered-proof"


@pytest.mark.parametrize(
    "content",
    [
        "resources: [https://example.com/base]",
        "resources: [../../outside]",
        "generators: [script.yaml]",
        "helmCharts: [{name: anything}]",
        "openapi: {path: schema.json}",
    ],
)
def test_kustomize_network_plugins_and_escape_are_refused(repository, monkeypatch, content):
    (repository / "kustomization.yaml").write_text(content)
    with pytest.raises(InvalidStateError):
        fetch(repository, monkeypatch, "kustomize")


def test_symlink_in_render_tree_is_refused(repository, monkeypatch):
    chart(repository)
    (repository / "stolen").symlink_to("/etc/passwd")
    with pytest.raises(InvalidStateError, match="symlink"):
        fetch(repository, monkeypatch, "helm")


def test_unvendored_dependency_is_refused(repository, monkeypatch):
    chart(repository)
    with (repository / "Chart.yaml").open("a") as file:
        file.write("dependencies:\n- name: missing\n  version: 1.0.0\n  repository: https://example.com\n")
    with pytest.raises(InvalidStateError, match="Vendor"):
        fetch(repository, monkeypatch, "helm")


def test_renderer_output_is_bounded_and_mapping_only():
    with pytest.raises(InvalidStateError):
        rendering.objects(b"a" * (4 * 1024 * 1024 + 1))
    with pytest.raises(InvalidStateError):
        rendering.objects(b"- not\n- a mapping\n")


def test_vendored_locked_chart_archive_is_offline_and_rendered(repository, monkeypatch):
    import io
    import tarfile

    chart(repository)
    with (repository / "Chart.yaml").open("a") as file:
        file.write("dependencies:\n- name: child\n  version: 1.2.3\n  repository: https://never-contact.example.test\n")
    (repository / "Chart.lock").write_text(
        "dependencies:\n- name: child\n  version: 1.2.3\n"
        "  repository: https://never-contact.example.test\ndigest: sha256:fixture\n"
    )
    (repository / "charts").mkdir()
    with tarfile.open(repository / "charts/child-1.2.3.tgz", "w:gz") as archive:
        for name, data in {
            "child/Chart.yaml": b"apiVersion: v2\nname: child\nversion: 1.2.3\n",
            "child/templates/config.yaml": (
                b"apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: child-proof\ndata:\n  message: child\n"
            ),
        }.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    _, objects = fetch(repository, monkeypatch, "helm")
    assert {o["metadata"]["name"] for o in objects} == {"gitops", "child-proof"}


@pytest.mark.parametrize("name", ["../../outside", "/absolute", "child/../../../outside"])
def test_vendored_archive_cannot_escape(repository, monkeypatch, name):
    import io
    import tarfile

    chart(repository)
    (repository / "charts").mkdir()
    with tarfile.open(repository / "charts/unsafe.tgz", "w:gz") as archive:
        member = tarfile.TarInfo(name)
        member.size = 1
        archive.addfile(member, io.BytesIO(b"x"))
    with pytest.raises(InvalidStateError, match="Unsafe"):
        fetch(repository, monkeypatch, "helm")
