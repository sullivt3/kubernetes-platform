"""Network discovery: find Linux servers by probing address ranges for SSH.

A probe is a plain TCP connect followed by reading the SSH identification banner
(RFC 4253 §4.2, e.g. ``SSH-2.0-OpenSSH_9.6p1 Ubuntu-3ubuntu13.5``), which most
distributions customise enough to hint at the OS. Nothing is authenticated and no
credential is sent; registering a discovered host runs the normal inspection.

Guard rails: only private, loopback and link-local ranges are accepted unless the
operator enables ``DISCOVERY_ALLOW_PUBLIC_RANGES``, and a scan is capped at
``MAX_PROBES`` connection attempts, ``DISCOVERY_CONCURRENCY`` at a time.

Every target gets an outcome (``OUTCOMES``). Probes run in rounds of one probe per
worker, and the scan checks ``should_stop`` between rounds, so a cancelled scan stops
within one round (at most two probe timeouts) and reports the targets it never probed.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field

from app.core.errors import ValidationFailedError

MAX_PROBES = 8192
MAX_WORKERS = 128  # upper bound for DISCOVERY_CONCURRENCY
MAX_RANGES = 32
MAX_PORTS = 8
TIMEOUT_RANGE = (0.2, 10.0)
DEFAULT_TIMEOUT = 1.5

# Outcome of one address/port target.
FOUND = "ssh"  # answered with an SSH identification banner
REFUSED = "refused"  # the connection was refused: reachable, nothing listening
TIMED_OUT = "timed_out"  # no answer within the timeout (filtered, or no host)
UNREACHABLE = "unreachable"  # no route, host down or another network error
NOT_SSH = "not_ssh"  # something accepted the connection but sent no SSH banner
SKIPPED = "skipped"  # never probed: the scan was stopped first
OUTCOMES = (FOUND, REFUSED, TIMED_OUT, UNREACHABLE, NOT_SSH, SKIPPED)
RANGE_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3})-(\d{1,3})$")

_OS_HINTS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"ubuntu", re.I), "Ubuntu"),
    (re.compile(r"debian|deb\d+u\d+", re.I), "Debian"),
    (re.compile(r"raspbian", re.I), "Raspberry Pi OS"),
    (re.compile(r"freebsd", re.I), "FreeBSD"),
    (re.compile(r"dropbear", re.I), "Embedded Linux (Dropbear)"),
    (re.compile(r"cisco|rosssh|mikrotik", re.I), "Network device"),
    (re.compile(r"microsoft|windows", re.I), "Windows (OpenSSH)"),
    # RHEL-family OpenSSH banners carry no distribution string.
    (re.compile(r"OpenSSH_\d", re.I), "Linux/Unix (OpenSSH)"),
]


@dataclass
class ProbeResult:
    address: str
    port: int
    banner: str
    os_hint: str | None
    hostname: str | None


def parse_targets(ranges: Iterable[str], *, allow_public: bool) -> list[str]:
    """Expand CIDRs (``10.0.0.0/24``), last-octet ranges (``10.0.0.10-20``) and single IPs."""
    addresses: list[str] = []
    for raw in ranges:
        item = raw.strip()
        if not item:
            continue
        match = RANGE_RE.match(item)
        hosts: list[ipaddress.IPv4Address | ipaddress.IPv6Address]
        try:
            if match:
                start = ipaddress.IPv4Address(match.group(1))
                end_octet = int(match.group(2))
                if end_octet > 255 or end_octet < int(str(start).rsplit(".", 1)[1]):
                    raise ValueError
                base = str(start).rsplit(".", 1)[0]
                hosts = [
                    ipaddress.IPv4Address(f"{base}.{o}")
                    for o in range(int(str(start).rsplit(".", 1)[1]), end_octet + 1)
                ]
            else:
                network = ipaddress.ip_network(item, strict=False)
                if network.num_addresses > MAX_PROBES:
                    raise ValidationFailedError(f"Range {item} is too large (max {MAX_PROBES} addresses per scan)")
                hosts = list(network.hosts()) if network.num_addresses > 2 else list(network)
        except ValueError:
            raise ValidationFailedError(
                f"'{item}' is not an IP address, CIDR (10.0.0.0/24) or range (10.0.0.10-20)"
            ) from None
        for host in hosts:
            if not allow_public and not (host.is_private or host.is_loopback or host.is_link_local):
                raise ValidationFailedError(
                    f"{host} is a public address. Only private, loopback and link-local ranges can be scanned "
                    "(an administrator can allow public ranges with DISCOVERY_ALLOW_PUBLIC_RANGES)."
                )
            addresses.append(str(host))
    unique = list(dict.fromkeys(addresses))
    if not unique:
        raise ValidationFailedError("No addresses to scan")
    return unique


def os_hint(banner: str) -> str | None:
    for pattern, label in _OS_HINTS:
        if pattern.search(banner):
            return label
    return None


def probe(address: str, port: int, timeout: float) -> ProbeResult | None:
    """The SSH server at ``address:port``, or None (whatever the reason)."""
    return probe_target(address, port, timeout)[1]


def probe_target(address: str, port: int, timeout: float) -> tuple[str, ProbeResult | None]:
    """Probe one target: its outcome, and the server found (only for ``FOUND``)."""
    try:
        sock = socket.create_connection((address, port), timeout=timeout)
    except ConnectionRefusedError:
        return REFUSED, None
    except TimeoutError:
        return TIMED_OUT, None
    except OSError:
        return UNREACHABLE, None
    data = b""
    with sock:
        try:
            sock.settimeout(timeout)
            while b"\n" not in data and len(data) < 512:
                chunk = sock.recv(256)
                if not chunk:
                    break
                data += chunk
        except OSError:
            pass  # connected, but no complete greeting in time
    banner = next((line for line in data.decode(errors="replace").splitlines() if line.startswith("SSH-")), "")
    if not banner:
        return NOT_SSH, None  # something listens, but it is not SSH
    try:
        hostname: str | None = socket.gethostbyaddr(address)[0]
    except OSError:
        hostname = None
    return FOUND, ProbeResult(address, port, banner.strip()[:255], os_hint(banner), hostname)


@dataclass
class ScanReport:
    hosts: list[dict[str, object]]
    """The SSH servers found, by address and port."""
    targets: dict[str, list[str]] = field(default_factory=dict)
    """Every other target as ``address:port``, by outcome (``REFUSED`` … ``SKIPPED``)."""
    probed: int = 0
    total: int = 0

    @property
    def complete(self) -> bool:
        return self.probed == self.total

    @property
    def counts(self) -> dict[str, int]:
        return {FOUND: len(self.hosts), **{k: len(v) for k, v in self.targets.items()}}


def endpoint(address: str, port: int) -> str:
    return f"[{address}]:{port}" if ":" in address else f"{address}:{port}"


def _key(target: tuple[str, int]) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, int]:
    return ipaddress.ip_address(target[0]), target[1]


def scan(
    addresses: list[str],
    ports: list[int],
    *,
    timeout: float = DEFAULT_TIMEOUT,
    concurrency: int = MAX_WORKERS,
    on_progress: Callable[[int, int], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> ScanReport:
    targets = [(a, p) for a in addresses for p in ports]
    if len(targets) > MAX_PROBES:
        raise ValidationFailedError(f"Scan too large: {len(targets)} probes (max {MAX_PROBES})")
    workers = max(1, min(concurrency, MAX_WORKERS, len(targets)))
    found: list[ProbeResult] = []
    other: dict[str, list[tuple[str, int]]] = {k: [] for k in OUTCOMES if k != FOUND}
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        # One probe per worker per round: a stop request waits for one round at most.
        for start in range(0, len(targets), workers):
            if should_stop and should_stop():
                break
            batch = targets[start : start + workers]
            for target, (outcome, result) in zip(
                batch, pool.map(lambda t: probe_target(t[0], t[1], timeout), batch), strict=True
            ):
                if result is not None:
                    found.append(result)
                else:
                    other[outcome].append(target)
            done += len(batch)
            if on_progress:
                on_progress(done, len(targets))
    other[SKIPPED] = targets[done:]
    found.sort(key=lambda r: (ipaddress.ip_address(r.address), r.port))
    return ScanReport(
        hosts=[asdict(r) for r in found],
        targets={k: [endpoint(a, p) for a, p in sorted(v, key=_key)] for k, v in other.items()},
        probed=done,
        total=len(targets),
    )
