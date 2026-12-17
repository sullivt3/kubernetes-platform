"""Phase 3 Step 5: run the real detect.sh on each supported OS family and prove it is read-only.

Source scripts/dev-env.sh, then run this script. For each image it starts a throwaway
container named kplatform-detect-<family>-<version> (removed afterwards), pipes detect.sh
to `bash -s` as an unprivileged user and as root, and checks:
- `docker diff` reports no filesystem change (the script wrote, created and deleted nothing);
- the output ends with the completion marker and parses;
- os_id/os_version_id are read from the image's /etc/os-release and the OS check passes;
- an image outside the matrix (Fedora 42) fails the OS check.

Public base images are pulled from Docker Hub when missing. Containers have no systemd and
may lack tools such as `ip`; the facts they cannot read show up as a partial inspection,
which is expected here and reported.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.modules.infrastructure import facts as facts_mod  # noqa: E402

# (image, expected os_id, expected support)
IMAGES = [
    ("fedora:43", "fedora", True),
    ("fedora:44", "fedora", True),
    ("fedora:45", "fedora", True),
    ("fedora:42", "fedora", False),
    ("ubuntu:22.04", "ubuntu", True),
    ("ubuntu:24.04", "ubuntu", True),
    ("debian:12", "debian", True),
    ("debian:13", "debian", True),
    ("redhat/ubi9:latest", "rhel", True),
    ("redhat/ubi8:latest", "rhel", True),
    ("rockylinux/rockylinux:9", "rocky", True),
    ("rockylinux/rockylinux:8", "rocky", True),
    ("almalinux:9", "almalinux", True),
    ("almalinux:8", "almalinux", True),
]


def docker(*args: str, stdin: str | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], input=stdin, capture_output=True, text=True, check=check, timeout=600)


def main() -> int:
    script = facts_mod.detect_script()
    failures: list[str] = []
    for image, os_id, supported in IMAGES:
        if docker("image", "inspect", image, check=False).returncode != 0:
            docker("pull", "--quiet", image)
        name = "kplatform-detect-" + image.replace("/", "-").replace(":", "-").replace(".", "-")
        docker("rm", "-f", name, check=False)
        docker("run", "-d", "--name", name, "--network", "none", image, "sleep", "600")
        try:
            # An unprivileged user (as inspection runs) and root (the worst case for writes).
            outputs = []
            for user in ("65534:65534", "0:0"):
                result = docker("exec", "-i", "-u", user, name, "bash", "-s", stdin=script, check=False)
                outputs.append(result.stdout)
            diff = docker("diff", name).stdout.strip()
            facts = facts_mod.parse_facts(outputs[0])
            os_check = next(c for c in facts_mod.evaluate(facts, sudo_ok=True) if c.key == "os")
            missing = facts_mod.missing_facts(facts)
            problems = []
            if diff:
                problems.append(f"filesystem changed: {diff.splitlines()}")
            if facts.get("inspection_complete") != "yes" or "inspection_complete=yes" not in outputs[1]:
                problems.append("output did not end with the completion marker")
            if facts.get("os_id") != os_id:
                problems.append(f"os_id {facts.get('os_id')!r}, expected {os_id!r}")
            if (os_check.status is facts_mod.CheckStatus.PASS) != supported:
                problems.append(f"OS check {os_check.status.value}: {os_check.message}")
            if outputs[0] != outputs[1] and facts_mod.parse_facts(outputs[1]).get("os_id") != os_id:
                problems.append("root run read a different OS")
            status = "FAIL" if problems else "PASS"
            print(
                f"{status} {image}: {facts.get('os_pretty_name')} → os {os_check.status.value}; "
                f"no filesystem change: {not diff}; unread in a container: {', '.join(missing) or 'none'}"
            )
            failures += [f"{image}: {p}" for p in problems]
        finally:
            docker("rm", "-f", name, check=False)
    if failures:
        print("\n".join(failures))
        return 1
    print(f"PASS: detect.sh is read-only and classifies {len(IMAGES)} images correctly")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
