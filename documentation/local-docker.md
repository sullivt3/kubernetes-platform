# Local Docker provider

Local Docker machines are privileged systemd containers (Ubuntu 24.04 with OpenSSH and a sudo
user) on the Docker host that the platform's worker uses, the approach Kind uses for its nodes.
The platform then treats each one like any SSH server: inspection, kubeadm and the cluster
lifecycle are the same. It is meant for development, demos and learning, not production
workloads. Source: [`local.py`](../backend/app/modules/providers/implementations/local.py).
`backend/tests/test_phase3_local_docker.py` keeps this page and the code in step.

## Host requirements

| Need | Detail |
|---|---|
| Docker | Docker Engine on Linux, or Docker Desktop (macOS, Windows) in Linux-containers mode. Validation refuses an engine running Windows containers. The worker must reach the Docker socket: the default (`DOCKER_HOST` or the system default) or a `unix://` / `npipe://` socket set as `docker_host`. On macOS, Docker Desktop's socket is `~/.docker/run/docker.sock`. |
| Privileged containers | Machines run with `--privileged`, a private cgroup namespace, `seccomp` and AppArmor unconfined, and `/lib/modules` mounted read-only, as Kubernetes nodes need. Access to the Docker daemon is equivalent to root on the Docker host: use this provider only on a workstation or lab host you control. |
| cgroup v2 | Current Kubernetes versions need cgroup v2. Validation warns on a cgroup v1 host. |
| Memory and CPU | About 2 GB of memory per Kubernetes node. Validation warns when Docker has less than 4096 MB. With `enforce_resources` (the default) each machine is limited to the CPU and memory requested. |
| Disk | Each machine keeps `/var` in its own volume (`<container>-var`): images, etcd and container data grow there. The node image is about 230 MB (plus the 140 MB `ubuntu:24.04` base). A full disk fails with `disk_full`. |
| Internet | The first machine builds the node image `kplatform/local-node:<content hash>` from `ubuntu:24.04`, which needs internet access from the Docker host. Later machines reuse it; it is built again if removed. |

### Addresses and ports

- **Network:** the machines share the connection's Docker network (`kplatform-local` by
  default), which the platform creates with the label `io.kplatform.network=true`. Without a
  configured `subnet`, it picks a free `/24` in `172.28.0.0/14` (172.28.0.0–172.31.255.255) that
  overlaps no existing Docker network. A network the platform did not create is used only if it
  has a subnet, and is never removed.
- **Fixed addresses:** each machine gets a fixed address from `.10–.199` of the subnet, kept as
  the label `io.kplatform.ip`. Docker assigns addresses again at every start, and a Kubernetes
  node whose address changes breaks its cluster, so the address is fixed at creation.
  `.200–.254` stay free for virtual IPs (kube-vip); `.1–.9` are the gateway and manual use.
- **Ports:** with `access: published_ports` (the default, when the platform runs on the Docker
  host) SSH (22) and the Kubernetes API (6443) are published on `127.0.0.1` at fixed host ports
  chosen at creation; Docker would choose new ephemeral ports at every restart. With
  `access: container_network` (the platform runs in a container on the same network) the
  machine's own address is used.

## After a Docker or worker restart

Containers have the restart policy `unless-stopped`, so they start again with Docker, with the
same fixed address, the same host ports and the same SSH host key (kept in the container's
`/etc`, so the pinned key stays valid). A provisioning step interrupted by a worker restart
runs again and reuses the container it created.

What can still go wrong is reported, not guessed. Every minute the platform compares each Local
Docker machine with its container (and **Check machines** on a connection does the same on
demand, for any provider that reports machine status). What needs attention is shown on the
machine as its **provider check**, with the time of the check:

| Code | Meaning |
|---|---|
| `port_in_use` | The container could not start because a published port is now taken by another program. Stop that program and start the machine, or destroy and provision it again for new ports. |
| `start_failed` | The container did not start, keeps restarting or is marked dead (Docker's error is quoted). |
| `address_changed` | The container runs with another address than its fixed one. |
| `network_detached` | The container is no longer on its network. |
| `ssh_endpoint_changed`, `api_endpoint_changed` | SSH or the Kubernetes API is published somewhere other than where the platform reaches it. |
| `missing` | The container no longer exists (removed outside the platform). |
| `provider_unreachable` | The Docker daemon could not be reached, so the machine's state at the provider is unknown. |
| `check_failed` | Docker could not report this machine. |

A stopped machine is not a problem: its power state is shown as stopped. The SSH monitor
separately reports whether SSH answers and whether the host key is still the pinned one.

## Failures

Operations that fail on the Docker host say why, with a code, and can be retried from the
operation page once the cause is fixed (a retried provision reuses what was already created):

| Code | When | What to do |
|---|---|---|
| `disk_full` | Docker reports "no space left on device" (creating the container, building the image). | Free space, for example `docker system prune` for unused images and build cache, or enlarge Docker Desktop's disk; then retry. |
| `port_in_use` | A published port is already allocated when a container starts. | Stop the program holding it, then retry. While provisioning, the platform already retries with other ports. |
| `image_pull_failed` | The base image `ubuntu:24.04` cannot be downloaded to build the node image. | Give the Docker host internet access (or a registry mirror), then retry. |
| `image_build_failed` | The node image build failed otherwise. | Retry; if it fails again, check the Docker host (the build's last lines are quoted). |

## Destroy and discovery

- **Destroy** removes only a container with the platform's label `io.kplatform.local-node=true`
  (anything else is refused), then its `/var` volume, then the network when the platform created
  it and no container, of any kind, still uses it. The operation's result and log list what was
  removed and anything left behind (for example a volume still in use), which then needs removing
  by hand.
- **Discovery** lists the containers with the platform's label on the connection's network,
  each matched to its inventory machine, and lists inventory machines whose container is gone.
