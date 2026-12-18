"""In-memory stand-in for the parts of the Docker SDK the local provider uses."""

from __future__ import annotations

import builtins
import contextlib
from typing import Any

import docker.errors


class FakeContainer:
    def __init__(self, engine: FakeDocker, name: str, image: str, kwargs: dict[str, Any]) -> None:
        self.engine = engine
        self.name = name
        self.image = image
        self.kwargs = kwargs
        self.labels: dict[str, str] = dict(kwargs.get("labels") or {})
        self.status = "running"
        self.id = (name.encode().hex() * 8)[:64]
        # Docker's State.Error after a failed start (e.g. "port is already allocated").
        self.state_error = ""
        # Set to stand for an address Docker gave the container instead of its fixed one.
        self.actual_ip: str | None = None
        # True once the container was disconnected from its network.
        self.detached = False

    @property
    def ip(self) -> str:
        network = self.kwargs.get("network")
        endpoint = (self.kwargs.get("networking_config") or {}).get(network) or {}
        return str(endpoint.get("IPAMConfig", {}).get("IPv4Address", ""))

    def host_ports(self) -> builtins.list[int]:
        return [int(host_port) for _host, host_port in (self.kwargs.get("ports") or {}).values()]

    @property
    def attrs(self) -> dict[str, Any]:
        network = self.kwargs.get("network")
        running = self.status == "running"
        ports = {
            port: [{"HostIp": host, "HostPort": str(host_port)}]
            for port, (host, host_port) in (self.kwargs.get("ports") or {}).items()
        }
        return {
            "Config": {"Image": self.image},
            "HostConfig": {
                "NanoCpus": self.kwargs.get("nano_cpus", 0),
                "Memory": int(str(self.kwargs.get("mem_limit", "0m")).rstrip("m")) * 1024 * 1024,
                "PortBindings": ports,
            },
            "NetworkSettings": {
                "Networks": {network: {"IPAddress": (self.actual_ip or self.ip) if running else ""}}
                if network and not self.detached
                else {},
                "Ports": ports if running else {},
            },
            "State": {"Status": self.status, "Error": self.state_error},
        }

    def reload(self) -> None:
        pass

    def start(self) -> None:
        taken = sorted(set(self.host_ports()) & self.engine.ports_in_use)
        if taken:
            self.status = "exited"
            self.state_error = (
                "driver failed programming external connectivity on endpoint "
                f"{self.name}: Bind for 127.0.0.1:{taken[0]} failed: port is already allocated"
            )
            raise docker.errors.APIError("500 Server Error", explanation=self.state_error)
        self.status, self.state_error = "running", ""

    def stop(self, timeout: int = 10) -> None:
        self.status = "exited"

    def restart(self, timeout: int = 10) -> None:
        self.status = "running"

    def remove(self, force: bool = False, v: bool = False) -> None:
        self.engine.containers_by_name.pop(self.name, None)


class FakeNetwork:
    def __init__(self, engine: FakeDocker, name: str, subnet: str | None, labels: dict[str, str] | None = None) -> None:
        self.engine = engine
        self.name = name
        self.subnet = subnet
        self.labels = dict(labels or {})

    def remove(self) -> None:
        if any(c.kwargs.get("network") == self.name for c in self.engine.containers_by_name.values()):
            raise docker.errors.APIError(f"error while removing network: network {self.name} has active endpoints")
        self.engine.network_map.pop(self.name, None)
        self.engine.removed_networks.append(self.name)

    @property
    def attrs(self) -> dict[str, Any]:
        containers = {
            c.id: {"IPv4Address": f"{c.ip}/24"}
            for c in self.engine.containers_by_name.values()
            if c.kwargs.get("network") == self.name and c.status == "running" and c.ip
        }
        return {
            "IPAM": {"Config": [{"Subnet": self.subnet}] if self.subnet else []},
            "Containers": containers,
            "Labels": self.labels,
        }

    def reload(self) -> None:
        pass


class _Images:
    def __init__(self, engine: FakeDocker) -> None:
        self.engine = engine

    def get(self, tag: str) -> str:
        if tag not in self.engine.image_tags:
            raise docker.errors.ImageNotFound(f"No such image: {tag}")
        return tag

    def build(self, **kwargs: Any) -> tuple[str, list[Any]]:
        if self.engine.build_error is not None:
            raise self.engine.build_error
        self.engine.builds.append(kwargs["tag"])
        self.engine.image_tags.add(kwargs["tag"])
        return kwargs["tag"], []


class _Networks:
    def __init__(self, engine: FakeDocker) -> None:
        self.engine = engine

    def get(self, name: str) -> FakeNetwork:
        if name not in self.engine.network_map:
            raise docker.errors.NotFound(f"network {name} not found")
        return self.engine.network_map[name]

    def create(self, name: str, driver: str, ipam: Any = None, labels: dict[str, str] | None = None) -> FakeNetwork:
        network = FakeNetwork(self.engine, name, ipam["Config"][0]["Subnet"] if ipam else None, labels)
        self.engine.network_map[name] = network
        return network

    def list(self) -> builtins.list[FakeNetwork]:
        return builtins.list(self.engine.network_map.values())


class _Containers:
    def __init__(self, engine: FakeDocker) -> None:
        self.engine = engine

    def get(self, name: str) -> FakeContainer:
        if name not in self.engine.containers_by_name:
            raise docker.errors.NotFound(f"No such container: {name}")
        return self.engine.containers_by_name[name]

    def run(self, image: str, **kwargs: Any) -> FakeContainer:
        if self.engine.run_error is not None:
            raise self.engine.run_error
        if image not in self.engine.image_tags:
            raise docker.errors.ImageNotFound(image)
        if kwargs.get("network") not in self.engine.network_map:
            raise docker.errors.APIError(f"network {kwargs.get('network')} not found")
        container = FakeContainer(self.engine, kwargs["name"], image, kwargs)
        in_use = {c.ip for c in self.engine.containers_by_name.values() if c.status == "running"}
        self.engine.containers_by_name[container.name] = container
        if container.ip and container.ip in in_use:
            # Like Docker: the container was created, starting it fails.
            container.status = "created"
            raise docker.errors.APIError("failed to set up container networking: Address already in use")
        for volume in kwargs.get("volumes") or {}:
            if not volume.startswith("/"):
                self.engine.volume_names.add(volume)  # a named volume is created with the container
        self.engine.runs.append(kwargs)
        return container

    def list(self, all: bool = False, filters: dict[str, Any] | None = None) -> builtins.list[FakeContainer]:
        wanted = (filters or {}).get("label") or []
        wanted = [wanted] if isinstance(wanted, str) else wanted
        pairs = [w.partition("=") for w in wanted]
        network = (filters or {}).get("network")
        return [
            c
            for c in self.engine.containers_by_name.values()
            if (all or c.status == "running")
            and builtins.all(c.labels.get(k) == v for k, _, v in pairs)
            and (network is None or c.kwargs.get("network") == network)
        ]


class _Volume:
    def __init__(self, engine: FakeDocker, name: str) -> None:
        self.engine = engine
        self.name = name

    def remove(self, force: bool = False) -> None:
        if self.name in self.engine.volumes_in_use:
            raise docker.errors.APIError(f"remove {self.name}: volume is in use")
        self.engine.volume_names.discard(self.name)
        self.engine.removed_volumes.append(self.name)


class _Volumes:
    def __init__(self, engine: FakeDocker) -> None:
        self.engine = engine

    def get(self, name: str) -> _Volume:
        if name not in self.engine.volume_names:
            raise docker.errors.NotFound(name)
        return _Volume(self.engine, name)


class _Api:
    @staticmethod
    def create_endpoint_config(ipv4_address: str) -> dict[str, Any]:
        return {"IPAMConfig": {"IPv4Address": ipv4_address}}


class FakeDocker:
    """Looks like ``docker.DockerClient`` for the calls the local provider makes."""

    def __init__(self) -> None:
        self.image_tags: set[str] = set()
        self.builds: list[str] = []
        self.network_map: dict[str, FakeNetwork] = {
            "bridge": FakeNetwork(self, "bridge", "172.17.0.0/16"),
            "kind": FakeNetwork(self, "kind", "172.28.0.0/24"),  # the provider must skip this subnet
        }
        self.containers_by_name: dict[str, FakeContainer] = {}
        self.volume_names: set[str] = set()
        self.removed_volumes: list[str] = []
        self.volumes_in_use: set[str] = set()
        self.removed_networks: list[str] = []
        # Host ports another program holds (a container publishing one cannot start).
        self.ports_in_use: set[int] = set()
        # Raised by images.build / containers.run when set (a failed build, a full disk).
        self.build_error: Exception | None = None
        self.run_error: Exception | None = None
        self.runs: list[dict[str, Any]] = []
        self.images = _Images(self)
        self.networks = _Networks(self)
        self.containers = _Containers(self)
        self.volumes = _Volumes(self)
        self.api = _Api()
        # Docker's daemon ID (``docker info`` "ID"); a test changes it to stand for another engine.
        self.engine_id = "FAKE:ENGINE:0001"

    def restart_daemon(self) -> None:
        """Like a Docker (or Docker Desktop) restart: containers that were running start again."""
        for container in builtins.list(self.containers_by_name.values()):
            if container.status == "running":
                with contextlib.suppress(docker.errors.APIError):  # left exited with its State.Error, as Docker does
                    container.start()

    def add_container(
        self, name: str, labels: dict[str, str], *, network: str | None = None, ports: dict[str, Any] | None = None
    ) -> FakeContainer:
        """A container that already exists on the engine (not created through the provider)."""
        container = FakeContainer(self, name, "ubuntu:24.04", {"labels": labels, "network": network, "ports": ports})
        self.containers_by_name[name] = container
        return container

    def ping(self) -> bool:
        return True

    def version(self) -> dict[str, Any]:
        return {"Version": "29.0.0"}

    def info(self) -> dict[str, Any]:
        return {
            "ID": self.engine_id,
            "OperatingSystem": "FakeOS",
            "NCPU": 8,
            "MemTotal": 16 * 1024**3,
            "CgroupVersion": "2",
        }

    def close(self) -> None:
        pass
