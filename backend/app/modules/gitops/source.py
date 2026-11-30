"""Isolated HTTPS/SSH Git fetches: TLS/DNS pinning, no checkout, hooks or submodules."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path, PurePosixPath
from typing import Annotated, Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, Field, model_validator

from app.core.errors import InvalidStateError
from app.modules.gitops.ssh_source import RELAY, PinnedSSH, SSHAuthentication, host_key
from app.modules.gitops.tunnel import PinnedTunnel
from app.modules.helm.catalog import Repository, values
from app.modules.helm.credentials import Authentication
from app.modules.helm.transport import check_url, permitted_address


def split_url(value):
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}@[A-Za-z0-9.-]+:[A-Za-z0-9_./-]+", value):
        user_host, path = value.split(":", 1)
        return urlsplit("ssh://" + user_host + (path if path.startswith("/") else "/" + path)), path
    parsed = urlsplit(value)
    return parsed, parsed.path


def is_ssh(value):
    return split_url(value)[0].scheme == "ssh"


class Configuration(BaseModel):
    url: str = Field(max_length=2048)
    branch: str = Field(default="main", pattern=r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
    path: str = Field(default=".", max_length=256)
    namespace: str = Field(pattern=r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$", max_length=63)
    allow_private_network: bool = False
    ca_pem: str | None = Field(default=None, max_length=65536)
    ssh_host_key: str | None = Field(default=None, max_length=8192)
    renderer: Literal["plain", "helm", "kustomize"] = "plain"
    release_name: str = Field(default="gitops", pattern=r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$", max_length=53)
    values_files: list[Annotated[str, Field(max_length=256)]] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def valid(self):
        parsed, remote_path = split_url(self.url)
        if parsed.scheme == "ssh":
            if (
                not parsed.hostname
                or not re.fullmatch(r"[A-Za-z0-9:.-]+", parsed.hostname)
                or parsed.hostname.startswith("-")
                or (parsed.port is not None and not 1 <= parsed.port <= 65535)
                or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", parsed.username or "")
                or parsed.password is not None
                or parsed.query
                or parsed.fragment
                or "\\" in self.url
            ):
                raise ValueError("Use ssh://user@host/path or user@host:path without passwords or query parameters")
            check_url("https://" + parsed.netloc.split("@", 1)[-1] + parsed.path, repository=True, private=True)
            if (parsed.port or 22) != 22 and not self.allow_private_network:
                raise ValueError("Custom SSH ports require administrator endpoint trust approval")
            if (
                not re.fullmatch(r"/[A-Za-z0-9_./-]+", parsed.path)
                or any(p in {"", ".", ".."} for p in parsed.path[1:].split("/"))
                or remote_path.startswith("-")
            ):
                raise ValueError("Use a repository path without traversal or shell syntax")
            if self.ca_pem or not self.ssh_host_key:
                raise ValueError("SSH requires a trusted host public key and no TLS CA bundle")
            key = host_key(self.ssh_host_key)
            self.ssh_host_key = key.get_name() + " " + key.get_base64()
        else:
            self.url = check_url(self.url, repository=True, private=self.allow_private_network)
            if parsed.scheme != "https" or self.ssh_host_key:
                raise ValueError("Use HTTPS without an SSH host key, or configure SSH explicitly")
            Repository(name="git", url=self.url, allow_private_network=self.allow_private_network, ca_pem=self.ca_pem)
        if (
            ".." in self.branch
            or "@{" in self.branch
            or "//" in self.branch
            or self.branch.endswith(("/", "."))
            or any(p.startswith(".") or p.endswith(".lock") for p in self.branch.split("/"))
        ):
            raise ValueError("Use a valid branch name")
        if self.path != "." and (
            not re.fullmatch(r"[A-Za-z0-9_./-]+", self.path)
            or any(p in {"", ".", ".."} for p in self.path.split("/"))
            or self.path.startswith("-")
        ):
            raise ValueError("Use a relative directory without traversal or wildcards")
        for value in self.values_files:
            if (
                not re.fullmatch(r"[A-Za-z0-9_./-]+", value)
                or value.startswith("/")
                or any(part in {"", ".", ".."} for part in value.split("/"))
            ):
                raise ValueError("Values files must be relative paths inside the chart")
        if self.renderer != "helm" and self.values_files:
            raise ValueError("Values files are supported only for Helm rendering")
        return self


class ApplicationInput(Configuration):
    name: str = Field(pattern=r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$", max_length=63)
    authentication: Authentication | SSHAuthentication | None = None
    clear_credentials: bool = False


class GitSource:
    def __init__(self, config: Configuration, authorization: str | SSHAuthentication | None = None, ctx=None):
        self.config, self.authorization, self.ctx = config, authorization, ctx
        self.temp = tempfile.TemporaryDirectory(prefix="kplatform-gitops-")
        self.root = Path(self.temp.name)
        self.binary = shutil.which("git")
        self.tunnel: PinnedTunnel | PinnedSSH | None = None
        self.deadline = time.monotonic() + 120
        self.env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL") if k in os.environ}
        self.env.update(
            HOME=str(self.root),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_TERMINAL_PROMPT="0",
            GIT_ASKPASS="",
            GIT_PROTOCOL_FROM_USER="0",
            GIT_ATTR_NOSYSTEM="1",
        )

    def __enter__(self):
        try:
            if not self.binary:
                raise InvalidStateError("Install Git 2.46 or newer on the API and worker hosts")
            match = re.search(rb"(\d+)\.(\d+)", self.run(["--version"]))
            if not match or tuple(map(int, match.groups())) < (2, 46):
                raise InvalidStateError("Install Git 2.46 or newer for verified DNS-pinned Git fetches")
            parsed, remote_path = split_url(self.config.url)
            host = parsed.hostname or ""
            port = parsed.port or (22 if parsed.scheme == "ssh" else 443)
            addresses = sorted({str(r[4][0]) for r in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)})
            if not addresses or any(not permitted_address(a, self.config.allow_private_network) for a in addresses):
                raise InvalidStateError("Repository endpoint is blocked by network policy")
            address = addresses[0]
            if ":" in address:
                address = "[" + address + "]"
            if parsed.scheme == "https":
                self.tunnel = PinnedTunnel(host, port, addresses[0], self.deadline)
            settings = {
                "protocol.allow": "never",
                "protocol.https.allow": "always",
                "http.followRedirects": "false",
                "http.proxy": self.tunnel.url if isinstance(self.tunnel, PinnedTunnel) else "",
                "http.sslVerify": "true",
                "http.curloptResolve": f"{host}:{port}:{address}",
                "http.lowSpeedLimit": "1024",
                "http.lowSpeedTime": "20",
                "credential.helper": "",
                "core.hooksPath": str(self.root / "no-hooks"),
                "fetch.recurseSubmodules": "false",
                "transfer.fsckObjects": "true",
                "gc.auto": "0",
                "maintenance.auto": "false",
                "http.maxRequests": "1",
            }
            if parsed.scheme == "ssh":
                if not isinstance(self.authorization, SSHAuthentication):
                    raise InvalidStateError("SSH repositories require a private-key credential")
                self.tunnel = PinnedSSH(
                    host,
                    port,
                    addresses[0],
                    parsed.username,
                    remote_path,
                    self.config.ssh_host_key,
                    self.authorization,
                    self.deadline,
                )
                relay = self.root / "ssh-relay.py"
                relay.write_text(RELAY)
                relay.chmod(0o600)
                self.env["GIT_SSH_COMMAND"] = shlex.join(
                    [Path(sys.executable).as_posix(), relay.as_posix(), str(self.tunnel.port)]
                )
                self.env["GIT_SSH_VARIANT"] = "ssh"
                self.env["KPLATFORM_GIT_SSH_TOKEN"] = self.tunnel.capability.hex()
                settings["protocol.https.allow"] = "never"
                settings["protocol.ssh.allow"] = "always"
            elif isinstance(self.authorization, str):
                settings["http.extraHeader"] = "Authorization: " + self.authorization
            if self.config.ca_pem:
                ca = self.root / "ca.pem"
                ca.write_text(self.config.ca_pem)
                ca.chmod(0o600)
                settings["http.sslCAInfo"] = str(ca)
            self.env["GIT_CONFIG_COUNT"] = str(len(settings))
            for i, (key, value) in enumerate(settings.items()):
                self.env[f"GIT_CONFIG_KEY_{i}"] = key
                self.env[f"GIT_CONFIG_VALUE_{i}"] = value
            self.run(["init", "--bare", "."])
            return self
        except BaseException:
            if self.tunnel:
                self.tunnel.close()
            self.temp.cleanup()
            raise

    def __exit__(self, *args):
        if self.tunnel:
            self.tunnel.close()
        self.temp.cleanup()

    def run(self, args, limit=4 * 1024 * 1024, *, binary=None, environment=None):
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(
                [binary or self.binary or "git", *args],
                cwd=self.root,
                env=environment if environment is not None else self.env,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=errors,
                start_new_session=os.name == "posix",
            )
            try:
                while process.poll() is None:
                    if self.ctx:
                        self.ctx.check_cancelled()
                    size = 0
                    for file in self.root.rglob("*"):
                        try:
                            if file.is_file():
                                size += file.stat().st_size
                        except FileNotFoundError:
                            pass  # Git atomically renames temporary packs/indexes during fetch.
                    if (
                        time.monotonic() > self.deadline
                        or size > 128 * 1024 * 1024
                        or output.tell() + errors.tell() > limit
                    ):
                        raise InvalidStateError("Repository exceeded fetch time, size or output limits")
                    time.sleep(0.1)
                if output.tell() + errors.tell() > limit or time.monotonic() > self.deadline:
                    raise InvalidStateError("Repository exceeded time or output limits")
                if process.returncode:
                    raise InvalidStateError(
                        "Source/render request failed; check URL, branch, authentication, trust and renderer inputs. "
                        "Raw output withheld."
                    )
                output.seek(0)
                data = output.read(limit + 1)
                if len(data) > limit:
                    raise InvalidStateError("Repository output exceeded supported limits")
                return data
            finally:
                if process.poll() is None:
                    if os.name == "posix":
                        os.killpg(process.pid, signal.SIGKILL)
                    else:
                        process.kill()
                    process.wait()

    def fetch(self, *, allow_empty: bool = False):
        self.run(
            [
                "fetch",
                "--depth=1",
                "--no-tags",
                "--no-recurse-submodules",
                "--",
                self.config.url,
                "refs/heads/" + self.config.branch,
            ]
        )
        commit = self.run(["rev-parse", "--verify", "FETCH_HEAD^{commit}"]).decode().strip()
        if not re.fullmatch(r"[a-f0-9]{40,64}", commit):
            raise InvalidStateError("Unsupported Git commit identifier")
        if self.config.renderer != "plain":
            from app.modules.gitops.rendering import render

            try:
                rendered = render(self, commit)
            except (OSError, ValueError, TypeError, KeyError, yaml.YAMLError, RecursionError, UnicodeError):
                raise InvalidStateError("Rendering failed: check bounded local inputs; raw data withheld") from None
            if not rendered and not allow_empty:
                raise InvalidStateError("Renderer produced no Kubernetes manifests")
            return commit, rendered
        listing = self.run(["ls-tree", "-rz", "--full-tree", commit, "--", self.config.path], 2 * 1024 * 1024)
        objects = []
        size = 0
        for entry in listing.split(b"\0"):
            if not entry:
                continue
            info, name = entry.split(b"\t", 1)
            mode, kind, sha = info.decode().split()
            file = name.decode("utf-8")
            if mode not in {"100644", "100755"} or kind != "blob":
                raise InvalidStateError("GitOps directories cannot contain symlinks or submodules")
            if not file.lower().endswith((".yaml", ".yml", ".json")):
                continue
            if PurePosixPath(file).name.lower() in {"kustomization.yaml", "kustomization.yml", "chart.yaml"}:
                raise InvalidStateError(
                    "This GitOps workflow requires rendered plain YAML, without Helm or Kustomize builds"
                )
            blob = self.run(["cat-file", "blob", sha], 1024 * 1024)
            size += len(blob)
            if size > 4 * 1024 * 1024:
                raise InvalidStateError("GitOps manifests exceed 4 MiB")
            try:
                # Shared bounded mapping validation prevents recursive YAML aliases/parser excerpts.
                text = blob.decode("utf-8")
                docs = list(yaml.safe_load_all(text))
                for obj in docs:
                    if obj is None:
                        continue
                    values(yaml.safe_dump(obj))
                    if not isinstance(obj, dict) or not all(obj.get(k) for k in ("apiVersion", "kind", "metadata")):
                        raise ValueError()
                    objects.append(obj)
                    if len(objects) > 100:
                        raise ValueError()
            except (ValueError, TypeError, yaml.YAMLError, RecursionError, UnicodeError):
                raise InvalidStateError(
                    "Repository contains unsupported YAML; use at most 100 bounded Kubernetes objects"
                ) from None
        if not objects:
            if not allow_empty:
                raise InvalidStateError("No Kubernetes YAML/JSON manifests found in the selected directory")
            tree = commit + "^{tree}" if self.config.path == "." else commit + ":" + self.config.path
            if self.run(["cat-file", "-t", tree]).strip() != b"tree":
                raise InvalidStateError("Empty applications require an existing manifest directory")
        return commit, objects
