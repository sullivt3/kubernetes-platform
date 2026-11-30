"""Offline, commit-pinned Helm/Kustomize rendering with bounded local inputs."""

import json
import os
import re
import shutil
import tarfile
from pathlib import PurePosixPath

import yaml

from app.core.errors import InvalidStateError, PlatformError
from app.modules.helm.catalog import values


def mapping(text):
    values(text)
    return yaml.safe_load(text) if text.strip() else {}


MAX_TREE = 16 * 1024 * 1024
MAX_FILES = 1000


def objects(data):
    if len(data) > 4 * 1024 * 1024:
        raise InvalidStateError("Rendered manifests exceed 4 MiB")
    result = []
    try:
        for obj in yaml.safe_load_all(data.decode()):
            if obj is None:
                continue
            values(yaml.safe_dump(obj))
            if not isinstance(obj, dict) or not all(obj.get(k) for k in ("apiVersion", "kind", "metadata")):
                raise ValueError()
            result.append(obj)
            if len(result) > 100:
                raise ValueError()
    except (PlatformError, ValueError, TypeError, yaml.YAMLError, UnicodeError, RecursionError):
        raise InvalidStateError("Use at most 100 bounded Kubernetes mappings; raw renderer output withheld") from None
    return result


def local(root, value, *, directory=False):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_./-]+", value) or value.startswith("/"):
        raise InvalidStateError("Renderer references must be existing local paths")
    path = (root / value).resolve()
    if not path.is_relative_to(root.resolve()) or not path.exists() or path.is_symlink():
        raise InvalidStateError("Renderer reference escapes or is missing from the pinned repository")
    if directory and not path.is_dir():
        raise InvalidStateError("Renderer directory is missing")
    return path


def materialize(source, commit):
    root = source.root.resolve() / "render-tree"
    root.mkdir(mode=0o700)
    entries = source.run(["ls-tree", "-rz", "--full-tree", commit], 2 * 1024 * 1024).split(b"\0")
    total, count = 0, 0
    for entry in entries:
        if not entry:
            continue
        info, raw_path = entry.split(b"\t", 1)
        mode, kind, sha = info.decode().split()
        name = PurePosixPath(raw_path.decode())
        if (
            "\\" in str(name)
            or ":" in str(name)
            or mode not in {"100644", "100755"}
            or kind != "blob"
            or name.is_absolute()
            or any(p in {"..", ".git"} for p in name.parts)
        ):
            raise InvalidStateError("Rendering refuses symlinks, submodules and unsafe tree paths")
        data = source.run(["cat-file", "blob", sha], 1024 * 1024)
        count += 1
        total += len(data)
        if count > MAX_FILES or total > MAX_TREE:
            raise InvalidStateError("Renderer tree exceeds 1,000 files or 16 MiB")
        path = root / str(name)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if path.exists():
            raise InvalidStateError("Renderer tree has colliding file paths on this filesystem")
        path.write_bytes(data)
        path.chmod(0o600)
    return root


def unpack_dependencies(root):
    total = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
    count = sum(1 for p in root.rglob("*") if p.is_file())
    for _ in range(8):
        archives = list(root.rglob("*.tgz"))
        if not archives:
            return
        for archive in archives:
            if archive.parent.name != "charts":
                raise InvalidStateError("Only vendored Helm dependency archives are supported")
            try:
                with tarfile.open(archive, "r:gz") as tar:
                    for member in tar:
                        count += 1
                        if count > MAX_FILES:
                            raise ValueError()
                        name = PurePosixPath(member.name)
                        if (
                            "\\" in str(name)
                            or ":" in str(name)
                            or name.is_absolute()
                            or any(p in {"..", ".git"} for p in name.parts)
                            or not (member.isfile() or member.isdir())
                        ):
                            raise ValueError()
                        dest = archive.parent / str(name)
                        if member.isdir():
                            dest.mkdir(parents=True, exist_ok=True, mode=0o700)
                            continue
                        total += member.size
                        if total > MAX_TREE or count > MAX_FILES or member.size > 1024 * 1024 or dest.exists():
                            raise ValueError()
                        file = tar.extractfile(member)
                        if file is None:
                            raise ValueError()
                        data = file.read(member.size + 1)
                        if len(data) != member.size:
                            raise ValueError()
                        dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                        dest.write_bytes(data)
                        dest.chmod(0o600)
                archive.unlink()
            except (tarfile.TarError, ValueError, OSError):
                raise InvalidStateError("Unsafe, oversized or duplicate vendored chart archive") from None
    raise InvalidStateError("Vendored Helm dependency nesting exceeds eight levels")


def helm_locks(root):
    try:
        for path in root.rglob("Chart.yaml"):
            chart = mapping(path.read_text())
            dependencies = chart.get("dependencies") or []
            if not dependencies:
                continue
            lock = mapping((path.parent / "Chart.lock").read_text())
            pinned = {(d["name"], d["version"]) for d in lock.get("dependencies", [])}
            for dependency in dependencies:
                version = dependency["version"]
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", dependency.get("alias", dependency["name"])):
                    raise ValueError()
                if (
                    not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?", version)
                    or (dependency["name"], version) not in pinned
                ):
                    raise ValueError()
                child = mapping(
                    (path.parent / "charts" / dependency.get("alias", dependency["name"]) / "Chart.yaml").read_text()
                )
                if child["version"] != version or child["name"] != dependency["name"]:
                    raise ValueError()
    except (OSError, KeyError, TypeError, ValueError):
        raise InvalidStateError(
            "Vendor every Helm dependency and pin matching exact Chart.yaml/Chart.lock versions"
        ) from None


def kustomize_inputs(root):
    allowed = {
        "apiVersion",
        "kind",
        "resources",
        "bases",
        "components",
        "namespace",
        "namePrefix",
        "nameSuffix",
        "commonLabels",
        "labels",
        "commonAnnotations",
        "images",
        "replicas",
        "patches",
        "patchesStrategicMerge",
        "patchesJson6902",
        "configMapGenerator",
        "secretGenerator",
        "generatorOptions",
        "replacements",
        "vars",
        "sortOptions",
        "buildMetadata",
    }
    for file in root.rglob("*"):
        if file.name not in {"kustomization.yaml", "kustomization.yml", "Kustomization"}:
            continue
        config = mapping(file.read_text())
        if set(config) - allowed:
            raise InvalidStateError(
                "Kustomize plugins, Helm inflation, remote schemas and unsupported extensions are disabled"
            )
        references: list[str] = []
        for key in ("resources", "bases", "components"):
            references.extend(config.get(key) or [])
        for key in ("patches", "patchesJson6902", "replacements"):
            for item in config.get(key) or []:
                if isinstance(item, dict) and "path" in item:
                    references.append(item["path"])
        for item in config.get("patchesStrategicMerge") or []:
            if isinstance(item, str) and not isinstance(yaml.safe_load(item), dict):
                references.append(item)
        for key in ("configMapGenerator", "secretGenerator"):
            for item in config.get(key) or []:
                references.extend(v.split("=", 1)[-1] for v in item.get("files", []))
                references.extend(item.get("envs", []))
                if item.get("env"):
                    references.append(item["env"])
        for reference in references:
            path = local(root, str(file.parent.relative_to(root) / reference))
            if not path.is_relative_to(root):
                raise InvalidStateError("Kustomize reference escapes repository")


def render(source, commit):
    root = materialize(source, commit)
    path = local(root, source.config.path, directory=True)
    state = source.root / "render-state"
    state.mkdir(mode=0o700)
    config = state / "kubeconfig"
    config.write_text("apiVersion: v1\nkind: Config\n")
    config.chmod(0o600)
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL") if k in os.environ}
    env.update(
        HOME=str(state),
        KUBECONFIG=str(config),
        HELM_CONFIG_HOME=str(state / "config"),
        HELM_CACHE_HOME=str(state / "cache"),
        HELM_DATA_HOME=str(state / "data"),
        HELM_PLUGINS=str(state / "plugins"),
    )
    if source.config.renderer == "helm":
        binary = shutil.which("helm")
        if (
            not binary
            or source.run(["version", "--template", "{{.Version}}"], binary=binary, environment=env).strip()
            != b"v4.3.2"
        ):
            raise InvalidStateError("Install pinned Helm 4.3.2 for GitOps rendering")
        unpack_dependencies(path)
        helm_locks(path)
        args = [
            "template",
            source.config.release_name,
            str(path),
            "--namespace",
            source.config.namespace,
            "--no-hooks",
            "--skip-tests",
            "--include-crds",
        ]
        for value in source.config.values_files:
            file = local(path, value)
            values(file.read_text())
            args.extend(["--values", str(file)])
    else:
        binary = shutil.which("kubectl")
        if not binary:
            raise InvalidStateError("Install pinned kubectl 1.37.2 for Kustomize rendering")
        version = json.loads(source.run(["version", "--client", "--output=json"], binary=binary, environment=env))
        if (
            version.get("clientVersion", {}).get("gitVersion") != "v1.37.2"
            or version.get("kustomizeVersion") != "v5.8.1"
        ):
            raise InvalidStateError("GitOps requires kubectl 1.37.2 / Kustomize 5.8.1")
        kustomize_inputs(root)
        args = ["kustomize", str(path), "--load-restrictor=LoadRestrictionsRootOnly"]
    return objects(source.run(args, binary=binary, environment=env))
