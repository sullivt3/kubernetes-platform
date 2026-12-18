"""Parse machine inspection output and evaluate Kubernetes prerequisites."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum
from functools import cache
from importlib import resources
from typing import Any


@cache
def detect_script() -> str:
    return (resources.files("app.modules.infrastructure") / "scripts" / "detect.sh").read_text().replace("\r\n", "\n")


def parse_facts(output: str) -> dict[str, str]:
    facts: dict[str, str] = {}
    for line in output.splitlines():
        key, sep, value = line.partition("=")
        if sep and key and key.replace("_", "").isalnum():
            facts[key.strip()] = value.strip()
    return facts


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except ValueError:
        return None


# Supported operating systems for the kubeadm installer. One table feeds the evaluation, the
# API (GET /catalog/machine-inspection) and documentation/machine-inspection.md (a test keeps
# them in step).
OS_FAMILIES: list[dict[str, Any]] = [
    {
        "id": "fedora",
        "name": "Fedora",
        "versions": ["43", "44", "45"],
        "package_manager": "dnf5",
        "notes": "Conventional DNF-managed installs (Server, Cloud, Workstation). Atomic desktops and CoreOS "
        "(ostree) images are refused.",
    },
    {
        "id": "ubuntu",
        "name": "Ubuntu",
        "versions": ["22.04", "24.04"],
        "package_manager": "apt",
        "notes": "LTS releases only.",
    },
    {"id": "debian", "name": "Debian", "versions": ["12", "13"], "package_manager": "apt", "notes": ""},
    {
        "id": "rhel",
        "name": "Red Hat Enterprise Linux",
        "versions": ["8", "9"],
        "package_manager": "dnf",
        "notes": "Any minor release.",
    },
    {
        "id": "rocky",
        "name": "Rocky Linux",
        "versions": ["8", "9"],
        "package_manager": "dnf",
        "notes": "Any minor release.",
    },
    {
        "id": "almalinux",
        "name": "AlmaLinux",
        "versions": ["8", "9"],
        "package_manager": "dnf",
        "notes": "Any minor release.",
    },
]
SUPPORTED_OS: dict[str, set[str]] = {f["id"]: set(f["versions"]) for f in OS_FAMILIES}
SUPPORTED_ARCH = {"x86_64", "aarch64"}
MIN_MEMORY_MB = 1700  # kubeadm requires ~2 GB; leave room for firmware reservations
MIN_CPUS_CONTROL_PLANE = 2
MIN_FREE_DISK_GB = 10

# Facts every complete inspection reports. A missing one makes the inspection partial: the
# checks that depend on it say "could not be determined" instead of judging a guessed value.
REQUIRED_FACTS = ("os_id", "arch", "cpu_cores", "memory_mb", "swap_mb", "systemd", "root_disk_free_gb")
COMPLETE_MARKER = "inspection_complete"


class CheckStatus(StrEnum):
    PASS = "pass"
    WARN = "warn"
    FAIL = "fail"


@dataclass(frozen=True)
class Check:
    key: str
    label: str
    status: CheckStatus
    message: str


@dataclass(frozen=True)
class CheckDefinition:
    key: str
    label: str
    meaning: str
    passes: str
    warns: str
    fails: str


CHECKS: list[CheckDefinition] = [
    CheckDefinition(
        "os",
        "Operating system",
        "The distribution and version (/etc/os-release) the installer supports.",
        "A family and version listed in the supported matrix.",
        "Never.",
        "Any other distribution or version, an unreadable /etc/os-release, or an immutable (ostree) image.",
    ),
    CheckDefinition(
        "arch",
        "CPU architecture",
        "The machine architecture (uname -m).",
        "x86_64 or aarch64.",
        "Never.",
        "Any other architecture, or it could not be read.",
    ),
    CheckDefinition(
        "systemd",
        "systemd",
        "kubelet and containerd run as systemd services.",
        "systemd is the running init system.",
        "Never.",
        "Another init system, or it could not be read.",
    ),
    CheckDefinition(
        "sudo",
        "Administrative access",
        "Installation needs root. Checked by running `true` with sudo, non-interactively.",
        "The SSH user is root, or sudo works (without a password for key logins; with the saved password "
        "for password logins).",
        "Never.",
        "sudo is refused or asks for a password the platform does not have.",
    ),
    CheckDefinition(
        "cpu",
        "CPU",
        "Logical CPUs (nproc).",
        f"At least {MIN_CPUS_CONTROL_PLANE}.",
        f"Fewer than {MIN_CPUS_CONTROL_PLANE} (enough for a worker; control-plane nodes are refused at install "
        "time), or it could not be read.",
        "Never.",
    ),
    CheckDefinition(
        "memory",
        "Memory",
        "Total memory (/proc/meminfo).",
        f"At least {MIN_MEMORY_MB} MB.",
        "Never.",
        f"Less than {MIN_MEMORY_MB} MB, or it could not be read.",
    ),
    CheckDefinition(
        "swap",
        "Swap",
        "Configured swap (/proc/meminfo). kubelet expects swap off by default.",
        "No swap.",
        "Swap is enabled (installation turns it off unless the cluster allows swap), or it could not be read.",
        "Never.",
    ),
    CheckDefinition(
        "selinux",
        "SELinux",
        "SELinux mode (getenforce).",
        "Permissive, disabled or not installed.",
        "Enforcing: kubeadm preparation sets it to permissive; K3s/RKE2 need their SELinux policy.",
        "Never.",
    ),
    CheckDefinition(
        "disk",
        "Disk space",
        "Free space on / (df).",
        f"At least {MIN_FREE_DISK_GB} GB free.",
        f"Less than {MIN_FREE_DISK_GB} GB free, or it could not be read.",
        "Never.",
    ),
    CheckDefinition(
        "network",
        "Network",
        "The IPv4 source address of the default route (ip route get).",
        "A primary IPv4 address exists.",
        "Never.",
        "No default route or no primary IPv4 address.",
    ),
    CheckDefinition(
        "internet",
        "Package repositories",
        "Whether https://pkgs.k8s.io answers (curl, 5 s).",
        "It answers with any HTTP status.",
        "It does not answer: installation also needs download.docker.com and registry.k8s.io (or mirrors).",
        "Never.",
    ),
    CheckDefinition(
        "dns",
        "DNS resolvers",
        "Nameservers in /etc/resolv.conf, which cluster DNS forwards to.",
        "At least one real (non-loopback) resolver, or loopback with systemd-resolved active.",
        "Only loopback resolvers without systemd-resolved (cluster DNS would loop), or none at all.",
        "Never.",
    ),
    CheckDefinition(
        "existing_cluster",
        "Existing Kubernetes",
        "Whether /etc/kubernetes/kubelet.conf or admin.conf exists, "
        "and whether the machine is a node of a cluster the platform manages.",
        "No existing Kubernetes configuration, or the machine is a node of the platform cluster it is assigned to.",
        "Kubernetes configuration exists but the machine is not a node of a platform cluster: "
        "it belongs to another cluster and must be reset before joining one.",
        "Never.",
    ),
]
CHECK_KEYS = [c.key for c in CHECKS]


def os_supported(facts: dict[str, str]) -> bool:
    if facts.get("immutable_os") == "yes":
        return False
    os_id = facts.get("os_id", "")
    version = facts.get("os_version_id", "")
    versions = SUPPORTED_OS.get(os_id)
    if versions is None:
        return False
    return version in versions or version.split(".")[0] in versions


def missing_facts(facts: dict[str, str]) -> list[str]:
    """Required facts that are absent or unreadable, plus the end marker when output was cut short."""
    missing = [k for k in REQUIRED_FACTS if not facts.get(k) or facts.get(k) == "unknown"]
    for key in ("cpu_cores", "memory_mb", "swap_mb", "root_disk_free_gb"):
        if key not in missing and _int(facts.get(key)) is None:
            missing.append(key)
    if facts.get(COMPLETE_MARKER) != "yes":
        missing.append(COMPLETE_MARKER)
    return missing


def describe_missing(missing: list[str]) -> str:
    """Plain words for a partial inspection."""
    parts = []
    facts = [k for k in missing if k != COMPLETE_MARKER]
    if facts:
        parts.append(f"could not read {', '.join(facts)}")
    if COMPLETE_MARKER in missing:
        parts.append("the inspection output ended early")
    text = "; ".join(parts)
    return text[:1].upper() + text[1:]


def evaluate(facts: dict[str, str], *, sudo_ok: bool, platform_cluster: tuple[str, str] | None = None) -> list[Check]:
    """Evaluate every check. ``platform_cluster`` is the (name, role) of the platform cluster the
    machine is assigned to, if any: its Kubernetes configuration is then expected, not a warning."""
    checks: list[Check] = []
    unknown = "could not be determined"

    def add(key: str, label: str, status: CheckStatus, message: str) -> None:
        checks.append(Check(key, label, status, message))

    pretty = facts.get("os_pretty_name") or facts.get("os_id") or "unknown"
    if os_supported(facts):
        add("os", "Operating system", CheckStatus.PASS, f"{pretty} is supported")
    elif facts.get("immutable_os") == "yes":
        add(
            "os",
            "Operating system",
            CheckStatus.FAIL,
            f"{pretty} is an immutable image; installation requires a conventional DNF/APT-managed host",
        )
    elif not facts.get("os_id") or facts.get("os_id") == "unknown":
        add("os", "Operating system", CheckStatus.FAIL, f"the operating system {unknown} (/etc/os-release unreadable)")
    else:
        supported = ", ".join(f"{k} {'/'.join(sorted(v))}" for k, v in SUPPORTED_OS.items())
        add("os", "Operating system", CheckStatus.FAIL, f"{pretty} is not supported (supported: {supported})")

    arch = facts.get("arch", "")
    add(
        "arch",
        "CPU architecture",
        CheckStatus.PASS if arch in SUPPORTED_ARCH else CheckStatus.FAIL,
        arch + " is supported"
        if arch in SUPPORTED_ARCH
        else (f"{arch} is not supported (x86_64 or aarch64)" if arch else f"the architecture {unknown}"),
    )

    systemd = facts.get("systemd")
    add(
        "systemd",
        "systemd",
        CheckStatus.PASS if systemd == "yes" else CheckStatus.FAIL,
        "systemd is the init system"
        if systemd == "yes"
        else ("systemd is required to run kubelet" if systemd == "no" else f"the init system {unknown}"),
    )
    add(
        "sudo",
        "Administrative access",
        CheckStatus.PASS if sudo_ok else CheckStatus.FAIL,
        "root or non-interactive sudo is available"
        if sudo_ok
        else "the SSH user needs root or sudo rights (passwordless sudo for key-based logins)",
    )

    cpus = _int(facts.get("cpu_cores"))
    if cpus is None:
        add("cpu", "CPU", CheckStatus.WARN, f"the CPU count {unknown}")
    else:
        add(
            "cpu",
            "CPU",
            CheckStatus.PASS if cpus >= MIN_CPUS_CONTROL_PLANE else CheckStatus.WARN,
            f"{cpus} core(s)"
            + ("" if cpus >= MIN_CPUS_CONTROL_PLANE else "; control-plane nodes need at least 2 (workers may use 1)"),
        )
    memory = _int(facts.get("memory_mb"))
    if memory is None:
        add("memory", "Memory", CheckStatus.FAIL, f"the amount of memory {unknown}")
    else:
        add(
            "memory",
            "Memory",
            CheckStatus.PASS if memory >= MIN_MEMORY_MB else CheckStatus.FAIL,
            f"{memory} MB" + ("" if memory >= MIN_MEMORY_MB else f"; at least {MIN_MEMORY_MB} MB is required"),
        )
    swap = _int(facts.get("swap_mb"))
    if swap is None:
        add("swap", "Swap", CheckStatus.WARN, f"swap {unknown}")
    else:
        add(
            "swap",
            "Swap",
            CheckStatus.PASS if swap == 0 else CheckStatus.WARN,
            "disabled"
            if swap == 0
            else f"{swap} MB enabled; it is disabled during installation unless the cluster allows swap",
        )
    selinux = facts.get("selinux", "").lower()
    if selinux == "enforcing":
        add(
            "selinux",
            "SELinux",
            CheckStatus.WARN,
            "enforcing; kubeadm preparation sets SELinux to permissive; K3s/RKE2 require their signed SELinux policy",
        )
    else:
        add("selinux", "SELinux", CheckStatus.PASS, "not installed" if selinux in ("", "absent") else selinux)
    free_disk = _int(facts.get("root_disk_free_gb"))
    if free_disk is None:
        add("disk", "Disk space", CheckStatus.WARN, f"free space on / {unknown}")
    else:
        add(
            "disk",
            "Disk space",
            CheckStatus.PASS if free_disk >= MIN_FREE_DISK_GB else CheckStatus.WARN,
            f"{free_disk} GB free on /"
            + ("" if free_disk >= MIN_FREE_DISK_GB else f"; at least {MIN_FREE_DISK_GB} GB is recommended"),
        )
    if not facts.get("primary_ip"):
        add("network", "Network", CheckStatus.FAIL, "no default route / primary IPv4 address detected")
    else:
        add("network", "Network", CheckStatus.PASS, f"primary address {facts['primary_ip']}")
    internet = facts.get("internet", "")
    add(
        "internet",
        "Package repositories",
        CheckStatus.PASS if internet.isdigit() and internet != "000" else CheckStatus.WARN,
        "pkgs.k8s.io is reachable"
        if internet.isdigit() and internet != "000"
        else (
            "pkgs.k8s.io is not reachable; installation needs access to pkgs.k8s.io, "
            "download.docker.com and registry.k8s.io"
        ),
    )
    nameservers = facts.get("nameservers", "").split()
    loopback_only = bool(nameservers) and all(ns.startswith("127.") or ns == "::1" for ns in nameservers)
    if not nameservers:
        add(
            "dns",
            "DNS resolvers",
            CheckStatus.WARN,
            "no nameservers in /etc/resolv.conf; package downloads, image pulls and cluster DNS need a resolver",
        )
    elif loopback_only and facts.get("systemd_resolved") != "active":
        add(
            "dns",
            "DNS resolvers",
            CheckStatus.WARN,
            f"/etc/resolv.conf only lists loopback nameservers ({', '.join(nameservers)}); cluster DNS would "
            "forward to itself. Set the cluster's kubelet resolv.conf option to a file with real "
            "upstream servers",
        )
    else:
        add("dns", "DNS resolvers", CheckStatus.PASS, ", ".join(nameservers))
    if (facts.get("has_kubelet_conf") == "yes" or facts.get("has_admin_conf") == "yes") and platform_cluster:
        name, role = platform_cluster
        add(
            "existing_cluster",
            "Existing Kubernetes",
            CheckStatus.PASS,
            f"{role.replace('_', '-')} node of cluster '{name}', which the platform manages",
        )
    elif facts.get("has_kubelet_conf") == "yes" or facts.get("has_admin_conf") == "yes":
        add(
            "existing_cluster",
            "Existing Kubernetes",
            CheckStatus.WARN,
            "this machine already belongs to a Kubernetes cluster; it must be reset before joining a new one",
        )
    else:
        add("existing_cluster", "Existing Kubernetes", CheckStatus.PASS, "no existing Kubernetes configuration")
    return checks


# ---- changes between inspections ------------------------------------------------------------

_TRACKED: list[tuple[str, str, str]] = [
    ("os_info", "pretty_name", "Operating system"),
    ("os_info", "kernel", "Kernel"),
    ("hardware", "architecture", "Architecture"),
    ("hardware", "cpu_cores", "CPU cores"),
    ("hardware", "memory_mb", "Memory (MB)"),
    ("hardware", "swap_mb", "Swap (MB)"),
    ("hardware", "root_disk_free_gb", "Free disk on / (GB)"),
]


def changes(previous: dict[str, Any] | None, current: dict[str, Any]) -> list[dict[str, Any]]:
    """What differs from the previous successful inspection, with check status changes explained.

    ``previous`` and ``current`` hold ``os_info``, ``hardware`` and ``checks`` as stored.
    """
    if not previous or not previous.get("checks"):
        return []
    found: list[dict[str, Any]] = []
    for section, key, label in _TRACKED:
        before = (previous.get(section) or {}).get(key)
        after = (current.get(section) or {}).get(key)
        if before != after:
            found.append({"kind": "fact", "key": key, "label": label, "before": before, "after": after})
    old = {c["key"]: c["status"] for c in previous.get("checks") or []}
    for check in current.get("checks") or []:
        # Inspections before December 2026 listed SELinux, disk, DNS and existing Kubernetes only
        # when they flagged something, so a check missing from an older record had passed.
        before_status = old.get(check["key"], CheckStatus.PASS.value)
        if before_status != check["status"]:
            found.append(
                {
                    "kind": "check",
                    "key": check["key"],
                    "label": check["label"],
                    "before": before_status,
                    "after": check["status"],
                    "reason": check["message"],
                }
            )
    return found


def describe_change(change: dict[str, Any]) -> str:
    before = "none" if change["before"] in (None, "") else change["before"]
    after = "none" if change["after"] in (None, "") else change["after"]
    if change["kind"] == "check":
        return f"{change['label']} check: {before} → {after} ({change['reason']})"
    return f"{change['label']}: {before} → {after}"


def summarize(facts: dict[str, str]) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, str]]]:
    """Split raw facts into (os_info, hardware, addresses) as stored on the machine."""
    os_info = {
        "id": facts.get("os_id"),
        "id_like": facts.get("os_id_like"),
        "variant": facts.get("os_variant_id"),
        "immutable": facts.get("immutable_os") == "yes",
        "version": facts.get("os_version_id"),
        "pretty_name": facts.get("os_pretty_name"),
        "kernel": facts.get("kernel"),
        "hostname": facts.get("hostname"),
        "package_manager": facts.get("package_manager"),
        "cgroup_version": facts.get("cgroup_version"),
        "selinux": facts.get("selinux"),
        "virtualization": facts.get("virtualization"),
        "kubernetes": {
            "kubeadm": facts.get("kubeadm_version") or None,
            "kubelet": facts.get("kubelet_version") or None,
            "containerd": facts.get("containerd_version") or None,
            "member_of_cluster": facts.get("has_kubelet_conf") == "yes",
        },
    }
    hardware = {
        "architecture": facts.get("arch"),
        "cpu_cores": _int(facts.get("cpu_cores")),
        "memory_mb": _int(facts.get("memory_mb")),
        "swap_mb": _int(facts.get("swap_mb")),
        "root_disk_gb": _int(facts.get("root_disk_gb")),
        "root_disk_free_gb": _int(facts.get("root_disk_free_gb")),
    }
    addresses = [{"type": "primary", "address": facts["primary_ip"]}] if facts.get("primary_ip") else []
    for ip in facts.get("all_ipv4", "").split():
        if ip != facts.get("primary_ip"):
            addresses.append({"type": "internal", "address": ip})
    return os_info, hardware, addresses


def checks_to_json(checks: list[Check]) -> list[dict[str, str]]:
    return [{k: str(v) for k, v in asdict(c).items()} for c in checks]
