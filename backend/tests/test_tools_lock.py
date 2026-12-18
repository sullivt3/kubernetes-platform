"""Keep scripts/tools.lock in step with the tool versions the backend insists on.

GitOps rendering and the Helm runtime refuse any Helm, kubectl or Kustomize other
than the pinned one. scripts/install-tools.sh installs what tools.lock lists, so a
version bump in one place without the other would leave a fresh machine unable to
render. The age pin guards the backup recipient format (see tools.lock).
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LOCK = ROOT / "scripts" / "tools.lock"
APP = ROOT / "backend" / "app"
PLATFORMS = {"darwin-arm64", "darwin-amd64", "linux-amd64", "linux-arm64"}
DOWNLOADED = {"python", "node", "kubectl", "helm", "age"}


def lock_entries() -> list[tuple[str, str, str, str]]:
    entries = []
    for line in LOCK.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            tool, version, platform, sha256 = line.split()
            entries.append((tool, version, platform, sha256))
    return entries


def locked_version(tool: str) -> str:
    versions = {version for name, version, _, _ in lock_entries() if name == tool}
    assert len(versions) == 1, f"{tool} must have one version in tools.lock, found {sorted(versions)}"
    return versions.pop()


def pinned_in_source(path: Path, pattern: str) -> set[str]:
    found = set(re.findall(pattern, (APP / path).read_text()))
    assert found, f"no pinned version matching {pattern!r} in {path}"
    return found


def test_every_downloaded_tool_is_pinned_for_every_platform_with_a_checksum() -> None:
    entries = lock_entries()
    for tool in DOWNLOADED:
        rows = [(platform, sha256) for name, _, platform, sha256 in entries if name == tool]
        assert {platform for platform, _ in rows} == PLATFORMS, tool
        assert len(rows) == len(PLATFORMS), f"{tool} has a duplicate platform line"
        for platform, sha256 in rows:
            assert re.fullmatch(r"[0-9a-f]{64}", sha256), f"{tool} {platform} checksum"
    assert {name for name, *_ in entries} == DOWNLOADED | {"postgres-client"}


@pytest.mark.parametrize(
    ("tool", "path", "pattern"),
    [
        ("helm", Path("modules/gitops/rendering.py"), r'b"v(\d+\.\d+\.\d+)"'),
        ("helm", Path("modules/helm/runtime.py"), r'b"v(\d+\.\d+\.\d+)"'),
        ("kubectl", Path("modules/gitops/rendering.py"), r'gitVersion"\) != "v(\d+\.\d+\.\d+)"'),
    ],
)
def test_lock_matches_versions_the_backend_requires(tool: str, path: Path, pattern: str) -> None:
    assert pinned_in_source(path, pattern) == {locked_version(tool)}


def test_age_stays_on_a_release_that_generates_x25519_recipients() -> None:
    # age 1.4 generates post-quantum recipients by default; backups/platform.py accepts X25519 only.
    assert 'r"age1[0-9a-z]{58}"' in (APP / "modules/backups/platform.py").read_text()
    major, minor, _ = (int(part) for part in locked_version("age").split("."))
    assert (major, minor) < (1, 4)
