# Machine inspection and prerequisites

Inspection is how the platform learns what an SSH machine is: its operating system, hardware, network and whether it can host Kubernetes.
It runs when a machine is registered, when its address changes, when a credential it uses is replaced, and whenever someone selects **Inspect** on the machine.

The tables on this page are the same rules the platform applies, and the same text appears in the app (machine details → **Checks and supported systems**) and at `GET /api/v1/catalog/machine-inspection`.
A test (`backend/tests/test_phase3_inspection.py`) fails if this page and the code disagree.

## What inspection does on the host

Inspection is read-only. It runs two things over SSH:

1. `true` through sudo (`sudo -n`, or `sudo -S` with the saved password for password logins), only to learn whether administrative access works.
2. `detect.sh` (`backend/app/modules/infrastructure/scripts/detect.sh`) **without sudo**. It reads `/etc/os-release`, `/proc/meminfo`, `uname`, `nproc`, `ip`, `df`, `getenforce`, `/etc/resolv.conf`, `systemctl is-active` and version commands, and makes one HTTPS request to `https://pkgs.k8s.io/`.

It installs nothing, changes no configuration, and writes no files.
Package installation, turning off swap, SELinux changes and firewall rules happen only later, in a cluster installation the user started.

## Supported operating systems

| Family | os-release `ID` | Versions | Package manager | Notes |
|---|---|---|---|---|
| Fedora | `fedora` | 43, 44, 45 | dnf5 | Conventional DNF-managed installs (Server, Cloud, Workstation). Atomic desktops and CoreOS (ostree) images are refused. |
| Ubuntu | `ubuntu` | 22.04, 24.04 | apt | LTS releases only. |
| Debian | `debian` | 12, 13 | apt |  |
| Red Hat Enterprise Linux | `rhel` | 8, 9 | dnf | Any minor release. |
| Rocky Linux | `rocky` | 8, 9 | dnf | Any minor release. |
| AlmaLinux | `almalinux` | 8, 9 | dnf | Any minor release. |

A version matches when `VERSION_ID` equals a listed version or its major part does (so RHEL `9.6` matches `9`).
Supported CPU architectures are `x86_64` and `aarch64`.
Anything else fails the **Operating system** check, which names the system and lists the supported ones.
Fedora-specific notes are in [`fedora.md`](fedora.md).

## Checks

Each check has one outcome besides pass: either a warning or a failure.
A **failure** blocks the machine from clusters: it stays in the *error* state until a later inspection passes.
A **warning** is shown and logged, and does not block.

| Check | What it means | Pass | Warn | Fail |
|---|---|---|---|---|
| Operating system | The distribution and version (/etc/os-release) the installer supports. | A family and version listed in the supported matrix. | Never. | Any other distribution or version, an unreadable /etc/os-release, or an immutable (ostree) image. |
| CPU architecture | The machine architecture (uname -m). | x86_64 or aarch64. | Never. | Any other architecture, or it could not be read. |
| systemd | kubelet and containerd run as systemd services. | systemd is the running init system. | Never. | Another init system, or it could not be read. |
| Administrative access | Installation needs root. Checked by running `true` with sudo, non-interactively. | The SSH user is root, or sudo works (without a password for key logins; with the saved password for password logins). | Never. | sudo is refused or asks for a password the platform does not have. |
| CPU | Logical CPUs (nproc). | At least 2. | Fewer than 2 (enough for a worker; control-plane nodes are refused at install time), or it could not be read. | Never. |
| Memory | Total memory (/proc/meminfo). | At least 1700 MB. | Never. | Less than 1700 MB, or it could not be read. |
| Swap | Configured swap (/proc/meminfo). kubelet expects swap off by default. | No swap. | Swap is enabled (installation turns it off unless the cluster allows swap), or it could not be read. | Never. |
| SELinux | SELinux mode (getenforce). | Permissive, disabled or not installed. | Enforcing: kubeadm preparation sets it to permissive; K3s/RKE2 need their SELinux policy. | Never. |
| Disk space | Free space on / (df). | At least 10 GB free. | Less than 10 GB free, or it could not be read. | Never. |
| Network | The IPv4 source address of the default route (ip route get). | A primary IPv4 address exists. | Never. | No default route or no primary IPv4 address. |
| Package repositories | Whether https://pkgs.k8s.io answers (curl, 5 s). | It answers with any HTTP status. | It does not answer: installation also needs download.docker.com and registry.k8s.io (or mirrors). | Never. |
| DNS resolvers | Nameservers in /etc/resolv.conf, which cluster DNS forwards to. | At least one real (non-loopback) resolver, or loopback with systemd-resolved active. | Only loopback resolvers without systemd-resolved (cluster DNS would loop), or none at all. | Never. |
| Existing Kubernetes | Whether /etc/kubernetes/kubelet.conf or admin.conf exists, and whether the machine is a node of a cluster the platform manages. | No existing Kubernetes configuration, or the machine is a node of the platform cluster it is assigned to. | Kubernetes configuration exists but the machine is not a node of a platform cluster: it belongs to another cluster and must be reset before joining one. | Never. |

A value the script could not read is never treated as zero or as the previous value: the check says "could not be determined" and takes its non-pass outcome.
Installers apply further limits at install time (for example, a control-plane node needs at least 2 CPUs).

## How old the facts are, and partial or failed inspections

Every machine carries:

| Field | Meaning |
|---|---|
| `inspected_at` | When the facts shown were gathered. |
| `inspection_attempted_at` | When the latest inspection ran, whatever its outcome. |
| `inspection_status` | `succeeded`, `partial` (the script ran but some facts could not be read, or its output ended early) or `failed`. Empty until the first inspection. |
| `inspection_error` | Why the latest inspection was partial or failed. |
| `inspection_changes` | What changed since the previous inspection (below). |

- **Partial:** the facts are replaced. Unreadable ones become empty, and their checks say so. Older values are never kept, so nothing older is shown as current.
- **Failed** (unreachable host, refused login, changed host key, script error): the earlier facts stay, with their own `inspected_at`. The app says the latest inspection failed and shows how old the facts are.
- **Address changed:** the facts from the old address are cleared before the new address is inspected.

**Addresses:** the machine's own IPv4 addresses are recorded: the primary address (the source of the default route) and the other global addresses as "internal". Addresses on pod-network, tunnel and virtual-bridge interfaces are left out, because they are not the machine's own: Kubernetes CNIs (`cali*`, `tunl*`, `vxlan*`, `flannel*`, `cni*`, `cilium*`, `weave`, `kube-ipvs*`, `kube-bridge`, `nodelocaldns`), Docker (`docker*`, `br-*`, `veth*`), libvirt (`virbr*`), LXC/LXD (`lxcbr*`, `lxdbr*`) and Podman (`podman*`). A plain Linux bridge such as `br0` that carries the host's own address is kept.

The script prints `inspection_complete=yes` as its last line. If that line is missing, the output was cut short and the inspection counts as partial.

## Re-inspection after an OS change or upgrade

Each inspection is compared with the previous one: the operating system, kernel, architecture, CPU count, memory, swap and free disk, and the status of every check.
The differences are stored in `inspection_changes`, logged on the operation as "Changed since the previous inspection: …", and listed in the machine details.
A check that changed status carries the reason, for example `Operating system check: fail → pass (Fedora Linux 44 (Server Edition) is supported)` after an upgrade from Fedora 42.
Support status follows the latest inspection: a machine whose failures are gone returns to *ready*.
