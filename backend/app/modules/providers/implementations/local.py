"""Local provider: Linux "machines" as containers on the operator's workstation.

Each machine is a privileged systemd container (Ubuntu 24.04 + OpenSSH + a sudo
user), the same approach Kind uses for its nodes. The platform then treats it like
any other server reached over SSH: inspection, kubeadm installation and cluster
lifecycle are unchanged. Intended for development, demos and learning — not for
production workloads.

Security: access to the Docker daemon is equivalent to root on the Docker host,
and the containers run privileged. Only configure this provider on a workstation
or lab host you control.
"""

from __future__ import annotations

import hashlib
import io
import ipaddress
import socket
import tarfile
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.modules.providers.base import InfrastructureProvider
from app.modules.providers.http import ProviderApiError, ProviderUnreachableError
from app.modules.providers.types import (
    CleanupReport,
    ConnectionCheckResult,
    ConnectionSummary,
    DiscoveredMachine,
    DiskInfo,
    Endpoint,
    HardwareSpec,
    ImplementationStatus,
    MachineAddress,
    MachineRef,
    MachineSpecRequest,
    MachineStatus,
    OSInfo,
    PowerAction,
    ProviderCapability,
    ProviderCategory,
    ProviderProblem,
    ProviderType,
)

NODE_IMAGE_DIR = Path(__file__).with_name("local_node")
NODE_IMAGE_REPO = "kplatform/local-node"
LABEL_MANAGED = "io.kplatform.local-node"
LABEL_NETWORK = "io.kplatform.network"
SSH_PORT = "22/tcp"
API_PORT = "6443/tcp"
# Machines get .10-.199 of the network; .200-.254 stay free for virtual IPs (kube-vip).
FIRST_HOST, LAST_HOST = 10, 199
CREATE_ATTEMPTS = 5
# Memory below which validation warns (one kubeadm node needs about 2 GB).
MIN_MEMORY_MB = 4096
CONFLICT_MARKERS = ("address already in use", "already allocated", "port is already allocated")


# Docker error text -> (code, what it means and what to do). Checked in order, case-insensitive.
FAILURES: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (
        ("no space left on device",),
        "disk_full",
        "The Docker host is out of disk space. Free space (for example `docker system prune` for unused "
        "images and build cache, or enlarge Docker Desktop's disk), then retry the operation.",
    ),
    (
        CONFLICT_MARKERS,
        "port_in_use",
        "A port the machine publishes on 127.0.0.1 is already in use by another program on the Docker host. "
        "Stop that program, then retry; or destroy the machine and provision it again to get new ports.",
    ),
)
IMAGE_PULL_MARKERS = (
    "pull access denied",
    "dial tcp",
    "no such host",
    "i/o timeout",
    "tls handshake",
    "manifest unknown",
    "toomanyrequests",
)


class LocalDockerError(ProviderApiError):
    """A Docker failure with a code (``disk_full``, ``port_in_use``, ``image_pull_failed``...)."""

    def __init__(self, message: str, *, code: str, status: int = 0) -> None:
        super().__init__(message, status=status, details={"reason": code})
        self.code = code


def explain(what: str, text: str, status: int = 0) -> ProviderApiError:
    """A Docker error as a clear message, with a code for the failures the platform knows."""
    lower = text.lower()
    for markers, code, meaning in FAILURES:
        if any(m in lower for m in markers):
            return LocalDockerError(f"{what}: {meaning} (Docker: {text})", code=code, status=status)
    return ProviderApiError(f"{what}: {text}", status=status)


def node_image_tag() -> str:
    """Content-addressed tag: changing the Dockerfile or entrypoint builds a new image."""
    digest = hashlib.sha256()
    for name in ("Dockerfile", "entrypoint.sh"):
        digest.update((NODE_IMAGE_DIR / name).read_bytes().replace(b"\r\n", b"\n"))
    return f"{NODE_IMAGE_REPO}:ubuntu-24.04-{digest.hexdigest()[:12]}"


def _build_context() -> io.BytesIO:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name in ("Dockerfile", "entrypoint.sh"):
            data = (NODE_IMAGE_DIR / name).read_bytes().replace(b"\r\n", b"\n")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755 if name.endswith(".sh") else 0o644
            tar.addfile(info, io.BytesIO(data))
    buffer.seek(0)
    return buffer


class LocalConfig(BaseModel):
    docker_host: str | None = Field(
        default=None,
        pattern=r"^(unix|npipe)://.+$",
        description="Docker daemon socket (unix:// or npipe://). Empty = the default for this system / DOCKER_HOST.",
    )
    network: str = Field(
        default="kplatform-local",
        pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$",
        description="Docker network shared by the machines (created if missing)",
    )
    subnet: str | None = Field(
        default=None,
        pattern=r"^\d{1,3}(\.\d{1,3}){3}/(1[6-9]|2[0-8])$",
        description="Subnet for the network (default: a free 172.28-31.x.0/24). Machines get fixed addresses in it.",
    )
    name_prefix: str = Field(
        default="kplatform-",
        pattern=r"^[a-z0-9][a-z0-9-]{0,20}$",
        description="Container name prefix (machine 'node-1' becomes 'kplatform-node-1')",
    )
    access: Literal["published_ports", "container_network"] = Field(
        default="published_ports",
        description=(
            "How the platform reaches the machines: through ports published on 127.0.0.1 (platform runs on this "
            "host) or directly on the Docker network (platform runs in a container attached to it)"
        ),
    )
    enforce_resources: bool = Field(default=True, description="Apply the requested CPU and memory as container limits")


class LocalProvider(InfrastructureProvider):
    provider_type = ProviderType.LOCAL
    display_name = "Local (Docker)"
    description = (
        "Linux machines as privileged systemd containers on this workstation (like Kind nodes). "
        "For development, demos and learning."
    )
    category = ProviderCategory.LOCAL
    capabilities = frozenset(
        {
            ProviderCapability.VALIDATE_CONNECTION,
            ProviderCapability.DISCOVER,
            ProviderCapability.PROVISION,
            ProviderCapability.DELETE,
            ProviderCapability.STATUS,
            ProviderCapability.SPECIFICATIONS,
            ProviderCapability.POWER,
        }
    )
    implementation_status = ImplementationStatus.AVAILABLE
    config_model = LocalConfig
    credential_required = False
    container_machines = True
    # The machines are containers on one Docker engine, attached to one network and subnet.
    identity_fields = ("docker_host", "network", "subnet")
    identity_details = ("engine_id",)

    @classmethod
    def connection_summary(cls, config: BaseModel) -> ConnectionSummary:
        cfg: LocalConfig = config  # type: ignore[assignment]
        return ConnectionSummary(
            endpoint=cfg.docker_host or "Default Docker socket (DOCKER_HOST or the system default)",
            tls_mode="local_socket",
            tls_detail=f"Network {cfg.network}" + (f", subnet {cfg.subnet}" if cfg.subnet else ""),
        )

    def __init__(self, config: BaseModel, credential: bytes | None) -> None:
        super().__init__(config, credential)
        self._client: Any = None
        # Seconds for each Docker API call; the background machine check uses a short one.
        self.timeout = 120

    @property
    def cfg(self) -> LocalConfig:
        return self.config  # type: ignore[return-value]

    # ---- docker plumbing --------------------------------------------------------

    def _docker(self) -> Any:
        if self._client is None:
            import docker

            try:
                self._client = (
                    docker.DockerClient(base_url=self.cfg.docker_host, timeout=self.timeout)
                    if self.cfg.docker_host
                    else docker.from_env(timeout=self.timeout)
                )
                self._client.ping()
            except docker.errors.DockerException as exc:
                self._client = None
                raise ProviderUnreachableError(f"Cannot reach the Docker daemon: {exc}") from exc
        return self._client

    def _call(self, what: str, fn: Any, *args: Any, **kwargs: Any) -> Any:
        import docker

        try:
            return fn(*args, **kwargs)
        except docker.errors.NotFound:
            raise
        except docker.errors.APIError as exc:
            raise explain(what, str(exc.explanation or exc), exc.status_code or 0) from exc
        except docker.errors.DockerException as exc:
            if any(m in str(exc).lower() for markers, _, _ in FAILURES for m in markers):
                raise explain(what, str(exc)) from exc
            raise ProviderUnreachableError(f"{what}: {exc}") from exc

    def _container(self, external_id: str) -> Any | None:
        import docker

        try:
            container = self._call("Inspect container", self._docker().containers.get, external_id)
        except docker.errors.NotFound:
            return None
        if container.labels.get(LABEL_MANAGED) != "true":
            raise ProviderApiError(f"Container '{external_id}' is not a platform-managed local node")
        return container

    def _ensure_network(self) -> Any:
        """The shared network, with a platform-chosen subnet so machines keep fixed IPs.

        Docker assigns container addresses dynamically at every start; a Kubernetes
        node whose IP changes after a restart breaks its cluster. Static addresses
        require a user-configured subnet, so the platform creates the network itself.
        """
        import docker
        from docker.types import IPAMConfig, IPAMPool

        client = self._docker()
        try:
            network = client.networks.get(self.cfg.network)
        except docker.errors.NotFound:
            subnet = ipaddress.ip_network(self.cfg.subnet or self._free_subnet(), strict=False)
            ipam = IPAMConfig(pool_configs=[IPAMPool(subnet=str(subnet), gateway=str(next(subnet.hosts())))])
            network = self._call(
                "Create network",
                client.networks.create,
                self.cfg.network,
                driver="bridge",
                ipam=ipam,
                labels={LABEL_NETWORK: "true"},
            )
            network.reload()
        if not self._subnet(network):
            raise ProviderApiError(
                f"Docker network '{self.cfg.network}' has no configured subnet; machines need fixed addresses. "
                "Choose another network name and the platform will create it."
            )
        return network

    @staticmethod
    def _subnet(network: Any) -> ipaddress.IPv4Network | None:
        for pool in (network.attrs.get("IPAM") or {}).get("Config") or []:
            try:
                net = ipaddress.ip_network(pool.get("Subnet", ""), strict=False)
            except ValueError:
                continue
            if isinstance(net, ipaddress.IPv4Network):
                return net
        return None

    def _free_subnet(self) -> str:
        used = []
        for network in self._call("List networks", self._docker().networks.list):
            network.reload()
            subnet = self._subnet(network)
            if subnet:
                used.append(subnet)
        for second in range(28, 32):
            for third in range(256):
                candidate = ipaddress.ip_network(f"172.{second}.{third}.0/24")
                if not any(candidate.overlaps(u) for u in used):
                    return str(candidate)
        raise ProviderApiError("No free 172.28.0.0/14 subnet found; set 'subnet' in the connection configuration")

    def _free_ip(self, network: Any, exclude: set[str] | None = None) -> str:
        network.reload()
        subnet = self._subnet(network)
        assert subnet is not None
        taken = {
            str(ipaddress.ip_interface(c["IPv4Address"]).ip)
            for c in (network.attrs.get("Containers") or {}).values()
            if c.get("IPv4Address")
        }
        # Also reserve addresses of stopped platform containers (not listed while stopped).
        for container in self._call(
            "List containers",
            self._docker().containers.list,
            all=True,
            filters={"label": f"{LABEL_NETWORK}={self.cfg.network}"},
        ):
            fixed = container.labels.get("io.kplatform.ip")
            if fixed:
                taken.add(fixed)
        taken |= exclude or set()
        hosts = list(subnet.hosts())
        for ip in hosts[FIRST_HOST - 1 : LAST_HOST]:  # .1-.9: gateway/manual, .200+: virtual IPs
            if str(ip) not in taken:
                return str(ip)
        raise ProviderApiError(f"No free address left in {subnet}")

    @staticmethod
    def _free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            return int(probe.getsockname()[1])

    @staticmethod
    def _image_error(text: str) -> ProviderApiError:
        lower = text.lower()
        if any(m in lower for markers, _, _ in FAILURES for m in markers):
            return explain("Building the node image", text)
        if any(m in lower for m in IMAGE_PULL_MARKERS):
            return LocalDockerError(
                "Building the node image failed: the base image (ubuntu:24.04) could not be downloaded. The first "
                f"machine needs internet access from the Docker host; check it, then retry. (Docker: {text})",
                code="image_pull_failed",
            )
        return LocalDockerError(
            f"Building the node image failed; retry the operation, and check the Docker host if it fails again. "
            f"(Docker: {text})",
            code="image_build_failed",
        )

    def ensure_image(self) -> str:
        import docker

        tag = node_image_tag()
        client = self._docker()
        try:
            client.images.get(tag)
        except docker.errors.ImageNotFound:
            try:
                client.images.build(fileobj=_build_context(), custom_context=True, tag=tag, rm=True, pull=True)
            except docker.errors.BuildError as exc:
                tail = " ".join(str(line.get("stream", "")).strip() for line in list(exc.build_log)[-5:])
                raise self._image_error(f"{exc.msg} {tail}".strip()) from exc
            except docker.errors.APIError as exc:
                raise self._image_error(str(exc.explanation or exc)) from exc
        return tag

    def _describe(self, container: Any) -> DiscoveredMachine:
        container.reload()
        attrs = container.attrs
        settings = attrs.get("NetworkSettings") or {}
        network = (settings.get("Networks") or {}).get(self.cfg.network) or {}
        ip = network.get("IPAddress") or container.labels.get("io.kplatform.ip", "")
        ports = settings.get("Ports") or {}

        def published(port: str) -> Endpoint | None:
            if self.cfg.access == "container_network":
                return Endpoint(host=ip, port=int(port.split("/")[0])) if ip else None
            bindings = ports.get(port) or ((attrs.get("HostConfig") or {}).get("PortBindings") or {}).get(port) or []
            if not bindings or not bindings[0].get("HostPort"):
                return None
            host = bindings[0].get("HostIp") or "127.0.0.1"
            return Endpoint(
                host="127.0.0.1" if host in ("0.0.0.0", "::", "") else host, port=int(bindings[0]["HostPort"])
            )

        host_config = attrs.get("HostConfig") or {}
        nano = host_config.get("NanoCpus") or 0
        memory = host_config.get("Memory") or 0
        return DiscoveredMachine(
            external_id=container.name,
            name=container.labels.get("io.kplatform.machine-name") or container.name,
            addresses=[MachineAddress(type="internal", address=ip)] if ip else [],
            power_state="running" if container.status == "running" else "stopped",
            hardware=HardwareSpec(
                cpu_cores=int(nano / 1e9) if nano else None,
                memory_mb=int(memory / (1024 * 1024)) if memory else None,
            ),
            os=OSInfo(family="debian", distribution="ubuntu", version="24.04"),
            provider_metadata={
                "container_id": container.id[:12],
                "image": (attrs.get("Config") or {}).get("Image", ""),
                "network": self.cfg.network,
            },
            ssh_endpoint=published(SSH_PORT),
            kube_api_endpoint=published(API_PORT),
            managed=container.labels.get(LABEL_MANAGED) == "true",
        )

    # ---- capabilities -------------------------------------------------------------

    def validate_connection(self) -> ConnectionCheckResult:
        client = self._docker()
        version = self._call("Read Docker version", client.version)
        info = self._call("Read Docker info", client.info)
        import docker

        try:
            client.images.get(node_image_tag())
            image = "present"
        except docker.errors.ImageNotFound:
            image = "built on first provision (needs internet access)"
        summary = f"Docker {version.get('Version')} on {info.get('OperatingSystem')}"
        memory_mb = int(info.get("MemTotal", 0) / (1024 * 1024))
        # The host requirements (documentation/local-docker.md) that Docker reports itself.
        if str(info.get("OSType", "linux")).lower() != "linux":
            return ConnectionCheckResult(
                ok=False,
                message=f"{summary} runs {info.get('OSType')} containers; machines need Linux containers "
                "(in Docker Desktop: Switch to Linux containers)",
                details={"os_type": str(info.get("OSType"))},
            )
        warnings = []
        if str(info.get("CgroupVersion", "2")) == "1":
            warnings.append("cgroup v1: current Kubernetes versions need cgroup v2")
        if memory_mb and memory_mb < MIN_MEMORY_MB:
            warnings.append(
                f"{memory_mb} MB of memory for Docker; a Kubernetes node needs about 2 GB, "
                f"so plan for {MIN_MEMORY_MB} MB or more"
            )
        return ConnectionCheckResult(
            ok=True,
            message=summary + (f"; warnings: {'; '.join(warnings)}" if warnings else ""),
            details={
                "docker_version": str(version.get("Version")),
                "os": str(info.get("OperatingSystem")),
                "cpus": str(info.get("NCPU")),
                "memory_mb": str(memory_mb),
                "cgroup_version": str(info.get("CgroupVersion")),
                "node_image": image,
                # Docker's ID for the daemon: a different value means a different engine.
                "engine_id": str(info.get("ID") or ""),
                **({"warnings": "; ".join(warnings)} if warnings else {}),
            },
        )

    def discover(self) -> list[DiscoveredMachine]:
        containers = self._call(
            "List containers",
            self._docker().containers.list,
            all=True,
            filters={"label": [f"{LABEL_MANAGED}=true", f"{LABEL_NETWORK}={self.cfg.network}"]},
        )
        return [self._describe(c) for c in containers]

    def provision(self, request: MachineSpecRequest) -> DiscoveredMachine:
        name = f"{self.cfg.name_prefix}{request.name}"
        existing = self._container(name)
        if existing is not None:  # idempotent: a retried step finds the container it created
            if existing.status == "running":
                return self._describe(existing)
            try:
                self._call("Start container", existing.start)
                return self._describe(existing)
            except ProviderApiError as exc:
                if not any(m in exc.message.lower() for m in CONFLICT_MARKERS):
                    raise
                # Left over from an attempt that lost an address race: recreate it.
                self._call("Remove container", existing.remove, force=True)
        if not request.ssh_public_key:
            raise ProviderApiError("A public SSH key is required to provision a local machine")

        image = self.ensure_image()
        network = self._ensure_network()
        client = self._docker()
        base: dict[str, Any] = {
            "name": name,
            "hostname": request.name,
            "detach": True,
            "privileged": True,
            "cgroupns": "private",
            "security_opt": ["seccomp=unconfined", "apparmor=unconfined"],
            "tmpfs": {"/run": "", "/run/lock": "", "/tmp": ""},
            "volumes": {
                "/lib/modules": {"bind": "/lib/modules", "mode": "ro"},
                f"{name}-var": {"bind": "/var", "mode": "rw"},
            },
            "environment": {"AUTHORIZED_KEY": request.ssh_public_key, "NODE_USER": request.ssh_username},
            "network": self.cfg.network,
            "restart_policy": {"Name": "unless-stopped"},
        }
        if self.cfg.enforce_resources:
            base["nano_cpus"] = int(request.cpu_cores * 1e9)
            base["mem_limit"] = f"{request.memory_mb}m"

        # Machines provisioned in parallel can pick the same free address or port; Docker rejects
        # the loser atomically, which then retries with another one.
        tried: set[str] = set()
        last_error = ""
        for _ in range(CREATE_ATTEMPTS):
            ip = self._free_ip(network, exclude=tried)
            kwargs = {
                **base,
                "networking_config": {self.cfg.network: client.api.create_endpoint_config(ipv4_address=ip)},
                "labels": {
                    LABEL_MANAGED: "true",
                    LABEL_NETWORK: self.cfg.network,
                    "io.kplatform.machine-name": request.name,
                    "io.kplatform.ip": ip,
                    **{f"io.kplatform.label.{k}": v for k, v in request.labels.items()},
                },
            }
            if self.cfg.access == "published_ports":
                # Fixed host ports: Docker re-randomizes ephemeral ports on every restart.
                kwargs["ports"] = {
                    SSH_PORT: ("127.0.0.1", self._free_port()),
                    API_PORT: ("127.0.0.1", self._free_port()),
                }
            try:
                container = self._call("Create container", client.containers.run, image, **kwargs)
            except ProviderApiError as exc:
                if not any(m in exc.message.lower() for m in CONFLICT_MARKERS):
                    raise
                last_error = exc.message
                tried.add(ip)
                leftover = self._container(name)  # `run` creates before starting: clean up
                if leftover is not None:
                    self._call("Remove container", leftover.remove, force=True)
                continue
            return self._describe(container)
        raise ProviderApiError(f"Could not allocate a free address/port after {CREATE_ATTEMPTS} attempts: {last_error}")

    def delete(self, machine: MachineRef) -> CleanupReport:
        """Remove the platform's container, its /var volume and, once unused, its network.

        Only a container with the platform's label is removed (``_container`` refuses others), and
        only a network the platform created. Anything that could not be removed is reported.
        """
        import docker

        report = CleanupReport()
        container = self._container(machine.external_id)
        if container is not None:
            self._call("Remove container", container.remove, force=True, v=False)
            report.removed.append(f"container {machine.external_id}")
        volume_name = f"{machine.external_id}-var"
        try:
            volume = self._docker().volumes.get(volume_name)
        except docker.errors.NotFound:
            volume = None
        if volume is not None:
            try:
                self._call("Remove volume", volume.remove, force=True)
                report.removed.append(f"volume {volume_name}")
            except ProviderApiError as exc:
                report.left_behind.append(f"volume {volume_name}: {exc.message}")
        self._remove_network_if_unused(report)
        return report

    def _remove_network_if_unused(self, report: CleanupReport) -> None:
        import docker

        try:
            network = self._docker().networks.get(self.cfg.network)
        except docker.errors.NotFound:
            return
        if (network.attrs.get("Labels") or {}).get(LABEL_NETWORK) != "true":
            return  # not created by the platform: never removed
        users = self._call(
            "List containers", self._docker().containers.list, all=True, filters={"network": self.cfg.network}
        )
        if users:
            return  # still used by other machines (or other containers)
        try:
            self._call("Remove network", network.remove)
            report.removed.append(f"network {self.cfg.network}")
        except ProviderApiError as exc:
            report.left_behind.append(f"network {self.cfg.network}: {exc.message}")

    def get_status(self, machine: MachineRef) -> MachineStatus:
        container = self._container(machine.external_id)
        if container is None:
            return MachineStatus(external_id=machine.external_id, exists=False, power_state="unknown")
        described = self._describe(container)
        return MachineStatus(
            external_id=machine.external_id,
            exists=True,
            power_state=described.power_state,
            addresses=described.addresses,
            ssh_endpoint=described.ssh_endpoint,
            kube_api_endpoint=described.kube_api_endpoint,
            problems=self._problems(container),
        )

    def _problems(self, container: Any) -> list[ProviderProblem]:
        """What Docker reports that needs attention (after ``_describe`` reloaded the container).

        A container stopped on purpose is not a problem. One that failed to start (for example
        because a published port is taken after a Docker restart), keeps restarting, or runs
        without its fixed address is.
        """
        attrs = container.attrs
        state = attrs.get("State") or {}
        status = str(state.get("Status") or container.status)
        error = str(state.get("Error") or "")
        problems: list[ProviderProblem] = []
        if error or status in ("dead", "restarting", "created"):
            detail = error or {
                "dead": "Docker marks it dead",
                "restarting": "it keeps restarting",
                "created": "it was created but never started",
            }.get(status, status)
            explained = explain(f"The container is {status}", detail)
            code = explained.code if isinstance(explained, LocalDockerError) else "start_failed"
            problems.append(ProviderProblem(code=code, message=explained.message))
        if status == "running":
            fixed = container.labels.get("io.kplatform.ip", "")
            network = ((attrs.get("NetworkSettings") or {}).get("Networks") or {}).get(self.cfg.network)
            actual = (network or {}).get("IPAddress", "")
            if network is None:
                problems.append(
                    ProviderProblem(
                        code="network_detached",
                        message=f"The container is not attached to network {self.cfg.network}, so it has lost "
                        f"its fixed address {fixed or ''}. Reconnect it, or destroy and provision it again.".replace(
                            "  ", " "
                        ),
                    )
                )
            elif fixed and actual and actual != fixed:
                problems.append(
                    ProviderProblem(
                        code="address_changed",
                        message=f"The container has {actual} instead of its fixed address {fixed}. A Kubernetes "
                        "node whose address changes breaks its cluster; destroy and provision it again.",
                    )
                )
        return problems

    def get_specifications(self, machine: MachineRef) -> HardwareSpec:
        container = self._container(machine.external_id)
        if container is None:
            raise ProviderApiError(f"Container '{machine.external_id}' does not exist", status=404)
        spec = self._describe(container).hardware or HardwareSpec()
        spec.disks = [DiskInfo(name=f"{machine.external_id}-var", size_gb=0, type="docker-volume")]
        return spec

    def set_power_state(self, machine: MachineRef, action: PowerAction) -> MachineStatus:
        container = self._container(machine.external_id)
        if container is None:
            raise ProviderApiError(f"Container '{machine.external_id}' does not exist", status=404)
        if action is PowerAction.START:
            self._call("Start container", container.start)
        elif action is PowerAction.STOP:
            self._call("Stop container", container.stop, timeout=60)
        else:
            self._call("Restart container", container.restart, timeout=60)
        return self.get_status(machine)

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
