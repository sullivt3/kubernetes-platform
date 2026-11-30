"""Install checksum-pinned kubectl for the isolated runtime image."""

import argparse
import hashlib
import platform
from pathlib import Path
from urllib.request import urlopen

VERSION = "1.37.2"
CHECKSUMS = {
    "darwin-amd64": "88379aff5c8111de6be0a394adffba2819e44cde269f3ab23cef76de1a48eaa8",
    "darwin-arm64": "55701af0d51815ee335f240e48acf0959c3c23017ed3fa816e880c4a92bae581",
    "linux-amd64": "c04487523e7aa7d1493f7808174c899db93d7a9cf57531420cd76b9bd415f8f4",
    "linux-arm64": "fcc16f63186659d9722014b7e02d5fdd2d4e669cb8c0ab66365d7d3b8ba03509",
}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--arch", required=True, choices=["amd64", "arm64"])
    p.add_argument("--os", default=platform.system().lower(), choices=["linux", "darwin"])
    p.add_argument("--destination", required=True)
    args = p.parse_args()
    with urlopen(f"https://dl.k8s.io/release/v{VERSION}/bin/{args.os}/{args.arch}/kubectl", timeout=60) as response:
        binary = response.read(100 * 1024 * 1024)
    if hashlib.sha256(binary).hexdigest() != CHECKSUMS[f"{args.os}-{args.arch}"]:
        raise SystemExit("kubectl checksum differs from the pinned official release")
    target = Path(args.destination)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(binary)
    target.chmod(0o755)


if __name__ == "__main__":
    main()
