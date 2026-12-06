"""Dependency-free PVC transfer helper. Mounted read-only; never receives credentials.

Only regular files, directories and contained relative symlinks are supported.
The archive carries a content/ownership digest independently verified on restore.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import stat
import sys
import tarfile
from pathlib import Path, PurePosixPath

LIMIT = 10 * 1024**3
FILES = 100_000
MANIFEST = ".kplatform-transfer.json"


def contained(name):
    p = PurePosixPath(name)
    if p.is_absolute() or ".." in p.parts or not p.parts or str(p) != name:
        raise ValueError("Unsafe archive path")
    return p


def entries(root):
    count = 0
    total = 0
    result = []
    for folder, dirs, files in os.walk(root, followlinks=False):
        for name in sorted(dirs + files):
            path = Path(folder) / name
            rel = path.relative_to(root).as_posix()
            contained(rel)
            if rel == MANIFEST:
                raise ValueError("Reserved transfer filename")
            s = path.lstat()
            if stat.S_IMODE(s.st_mode) & (0o4000 if stat.S_ISDIR(s.st_mode) else 0o7000):
                raise ValueError("Special permission bits are unsupported")
            count += 1
            if count > FILES:
                raise ValueError("Too many files")
            row = [rel, stat.S_IMODE(s.st_mode), s.st_uid, s.st_gid]
            if stat.S_ISREG(s.st_mode):
                total += s.st_size
                if total > LIMIT:
                    raise ValueError("Volume exceeds transfer limit")
                h = hashlib.sha256()
                with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        h.update(chunk)
                row += ["file", s.st_size, h.hexdigest()]
            elif stat.S_ISDIR(s.st_mode):
                row += ["dir"]
            elif stat.S_ISLNK(s.st_mode):
                link = os.readlink(path)
                # Deliberately stricter than tar: no upward traversal, even within the PVC.
                contained(link)
                row += ["link", link]
            else:
                raise ValueError("Unsupported volume entry")
            result.append(row)
    result.sort(key=lambda r: r[0])
    digest = hashlib.sha256(json.dumps(result, separators=(",", ":")).encode()).hexdigest()
    root_stat = root.stat()
    return {
        "digest": digest,
        "files": count,
        "bytes": total,
        "root": [stat.S_IMODE(root_stat.st_mode), root_stat.st_uid, root_stat.st_gid],
    }, result


def export(root, output):
    summary, rows = entries(root)
    with tarfile.open(fileobj=output, mode="w|") as archive:
        for row in rows:
            path = root / row[0]
            s = path.lstat()
            info = tarfile.TarInfo(row[0])
            info.uid, info.gid, info.mode, info.mtime = s.st_uid, s.st_gid, stat.S_IMODE(s.st_mode), s.st_mtime
            if row[4] == "dir":
                info.type = tarfile.DIRTYPE
                archive.addfile(info)
            elif row[4] == "link":
                info.type, info.linkname = tarfile.SYMTYPE, row[5]
                archive.addfile(info)
            else:
                info.size = s.st_size
                with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as source:
                    archive.addfile(info, source)
        end, _ = entries(root)
        if end != summary:
            raise ValueError("Volume changed during transfer")
        data = json.dumps(summary).encode()
        info = tarfile.TarInfo(MANIFEST)
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))


def restore(root, source):
    if any(p.name != "lost+found" or not p.is_dir() or p.is_symlink() or any(p.iterdir()) for p in root.iterdir()):
        raise ValueError("Restore requires an empty volume")
    # An empty filesystem-created lost+found is not application data.
    if (root / "lost+found").exists():
        (root / "lost+found").rmdir()
    expected = None
    seen: set[str] = set()
    directories = []
    total = 0
    with tarfile.open(fileobj=source, mode="r|") as archive:
        for item in archive:
            if item.name in seen or len(seen) >= FILES + 1:
                raise ValueError("Duplicate or oversized archive")
            seen.add(item.name)
            if item.name == MANIFEST:
                if not item.isfile() or item.size > 4096:
                    raise ValueError("Invalid transfer manifest")
                manifest_stream = archive.extractfile(item)
                if manifest_stream is None:
                    raise ValueError("Missing manifest bytes")
                expected = json.loads(manifest_stream.read())
                continue
            contained(item.name)
            if expected is not None:
                raise ValueError("Manifest must be last")
            path = root / item.name
            parent = path.parent
            while parent != root:
                if parent.is_symlink():
                    raise ValueError("Symlink ancestor")
                parent = parent.parent
            path.parent.mkdir(parents=True, exist_ok=True)
            if item.isdir():
                path.mkdir(exist_ok=True)
                directories.append((path, item))
            elif item.issym():
                contained(item.linkname)
                path.symlink_to(item.linkname)
                os.chown(path, item.uid, item.gid, follow_symlinks=False)
            elif item.isfile():
                total += item.size
                if total > LIMIT:
                    raise ValueError("Archive exceeds volume limit")
                with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), "wb") as out:
                    incoming = archive.extractfile(item)
                    if incoming is None:
                        raise ValueError("Missing file bytes")
                    while chunk := incoming.read(1024 * 1024):
                        out.write(chunk)
                os.chown(path, item.uid, item.gid)
                path.chmod(item.mode & 0o777)  # never restore setuid/setgid/sticky bits
                os.utime(path, (item.mtime, item.mtime))
            else:
                raise ValueError("Unsupported archive entry")
        for path, item in reversed(directories):
            os.chown(path, item.uid, item.gid)
            path.chmod(item.mode & 0o3777)
            os.utime(path, (item.mtime, item.mtime))
    if not expected or not isinstance(expected.get("root"), list) or len(expected["root"]) != 3:
        raise ValueError("Missing root ownership metadata")
    mode, uid, gid = expected["root"]
    if mode & ~0o3777:
        raise ValueError("Unsafe root mode")
    os.chown(root, uid, gid)
    root.chmod(mode)
    actual, _ = entries(root)
    if not expected or actual != expected:
        raise ValueError("Restored volume verification failed")
    if (root / "grafana.db").exists():
        db = root / "grafana.db"
        if db.is_symlink() or not db.is_file():
            raise ValueError("Unsafe Grafana database")
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as connection:
            if connection.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("Grafana SQLite integrity failed")
            actual["dashboards"] = len(dashboard_uids(connection))
            actual["sqlite_integrity"] = "ok"
    return actual


def probe(contract):
    """Capture/compare bounded historical query results; emit no raw data in logs."""
    import time
    from urllib.parse import urlencode
    from urllib.request import ProxyHandler, build_opener

    opener = build_opener(ProxyHandler({}))

    def get(component, path, parameters=None, *, raw=False):
        base = contract["endpoints"][component]
        with opener.open(base + path + ("?" + urlencode(parameters) if parameters else ""), timeout=15) as response:
            data = response.read(2 * 1024**2 + 1)
        if len(data) > 2 * 1024**2:
            raise ValueError("Probe response exceeds limit")
        return data if raw else json.loads(data)

    point = contract.get("point", int(time.time()) - 10)
    start, end = contract.get("start", (point - 300) * 10**9), contract.get("end", point * 10**9)
    prom = get("prometheus", "/api/v1/query", {"query": "up", "time": point})
    if prom.get("status") != "success" or not prom.get("data", {}).get("result"):
        raise ValueError("Historical metric probe has no samples")
    metrics = sorted(prom["data"]["result"], key=lambda r: json.dumps(r, sort_keys=True))
    loki = get(
        "loki",
        "/loki/api/v1/query_range",
        {"query": contract["selector"], "start": start, "end": end, "limit": 100, "direction": "forward"},
    )
    if loki.get("status") != "success" or not loki.get("data", {}).get("result"):
        raise ValueError("Historical log probe has no lines")
    logs = sorted(loki["data"]["result"], key=lambda r: json.dumps(r, sort_keys=True))
    health_started = time.monotonic()
    grafana = get("grafana", "/api/health")
    health_latency = round((time.monotonic() - health_started) * 1000, 3)
    if grafana.get("database") != "ok":
        raise ValueError("Grafana database unhealthy")
    get("alloy", "/-/ready", raw=True)
    result = {
        "grafana_health_latency_ms": health_latency,
        "point": point,
        "start": start,
        "end": end,
        "selector": contract["selector"],
        "endpoints": contract["endpoints"],
        "metrics_digest": hashlib.sha256(json.dumps(metrics, sort_keys=True).encode()).hexdigest(),
        "logs_digest": hashlib.sha256(json.dumps(logs, sort_keys=True).encode()).hexdigest(),
    }
    for field in ("metrics_digest", "logs_digest"):
        if contract.get(field) and contract[field] != result[field]:
            raise ValueError("Historical recovery probe differs")
    if contract.get("metrics_digest"):
        fresh_since = max(contract.get("collection_since", point + 5), time.time() - 300)
        fresh_collection = False
        for _ in range(30):
            fresh = get("prometheus", "/api/v1/query", {"query": "timestamp(up)"})
            if any(float(r["value"][1]) > fresh_since for r in fresh.get("data", {}).get("result", [])):
                fresh_collection = True
                break
            time.sleep(2)
        if not fresh_collection:
            raise ValueError("Collection has not resumed")
        result["fresh_collection"] = True
        target_namespace = contract.get("target_namespace")
        if target_namespace:
            fresh_logs = False
            for _ in range(30):
                response = get(
                    "loki",
                    "/loki/api/v1/query_range",
                    {
                        "query": '{namespace="' + target_namespace + '"}',
                        "start": int(fresh_since) * 10**9,
                        "end": time.time_ns(),
                        "limit": 1,
                    },
                )
                if response.get("status") == "success" and response.get("data", {}).get("result"):
                    fresh_logs = True
                    break
                time.sleep(2)
            if not fresh_logs:
                raise ValueError("Log collection has not resumed in the replacement namespace")
            result["fresh_logs"] = True
    return result


def dashboard_uids(connection):
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    values: set[str] = set()
    if "dashboard" in tables:
        values.update(
            row[0] for row in connection.execute("SELECT uid FROM dashboard WHERE uid IS NOT NULL LIMIT 10001")
        )
    if "resource" in tables:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(resource)")}
        if {"group", "resource", "name"}.issubset(columns):
            values.update(
                row[0]
                for row in connection.execute(
                    'SELECT name FROM resource WHERE "group"=? AND resource=? LIMIT 10001',
                    ("dashboard.grafana.app", "dashboards"),
                )
            )
    if len(values) > 10000:
        raise ValueError("Dashboard inventory exceeds recovery limits")
    return values


def sqlite_report(root, expected_uids):
    db = root / "grafana.db"
    if db.is_symlink() or not db.is_file():
        raise ValueError("Missing Grafana SQLite database")
    connection = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        if connection.execute("PRAGMA integrity_check").fetchone() != ("ok",):
            raise ValueError("Grafana SQLite integrity failed")
        uids = dashboard_uids(connection)
        if len(uids) > 10000 or not set(expected_uids).issubset(uids):
            raise ValueError("Recovered dashboards differ")
        return {"sqlite_integrity": "ok", "dashboards": len(uids), "expected_dashboards_present": True}
    finally:
        connection.close()


if __name__ == "__main__":
    try:
        if sys.argv[1] == "export":
            export(Path("/data"), sys.stdout.buffer)
        elif sys.argv[1] == "restore":
            print(json.dumps(restore(Path("/data"), sys.stdin.buffer)))
        elif sys.argv[1] == "probe":
            print(json.dumps(probe(json.load(sys.stdin))))
        else:
            raise ValueError("Unknown helper action")
    except Exception:
        print("Volume transfer failed; details withheld", file=sys.stderr)
        sys.exit(1)
