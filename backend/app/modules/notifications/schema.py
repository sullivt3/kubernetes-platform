"""Public input is never a secret input: credentials are separately encrypted resources."""

from __future__ import annotations

import re
import uuid
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator


def default_severities() -> list[Literal["warning", "critical"]]:
    return ["warning", "critical"]


class DestinationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    destination_id: uuid.UUID | None = None
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    kind: Literal["email", "webhook"]
    enabled: bool = False
    host: str = Field(default="", max_length=253)
    port: int = Field(default=587, ge=1, le=65535)
    tls: Literal["starttls", "implicit", "test_plain"] = "starttls"
    sender: str = Field(default="", max_length=254)
    recipient: str = Field(default="", max_length=254)
    url: str = Field(default="", max_length=2048)
    credential_id: uuid.UUID | None = None
    severities: list[Literal["warning", "critical"]] = Field(
        default_factory=default_severities, min_length=1, max_length=2
    )
    sources: list[str] = Field(default_factory=list, max_length=20)
    send_resolved: bool = True
    sustain_seconds: int = Field(default=60, ge=0, le=3600)
    max_per_hour: int = Field(default=30, ge=1, le=120)

    @model_validator(mode="after")
    def valid(self):
        if self.kind == "email":
            for value in [self.sender, self.recipient]:
                if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", value):
                    raise ValueError("A single mailbox is required for sender and recipient")
            if not re.fullmatch(r"[A-Za-z0-9.:-]+", self.host):
                raise ValueError("SMTP requires a hostname or IP address")
        else:
            parsed = urlsplit(self.url)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
                or any(ord(c) < 33 for c in self.url)
            ):
                raise ValueError("Webhooks require HTTPS without userinfo, query strings or fragments")
            self.host, self.port = parsed.hostname, parsed.port or 443
        if set(self.sources) - {
            "nodes",
            "pods",
            "deployments",
            "events",
            "api",
            "cpu",
            "memory",
            "disk",
            "network",
            "targets",
            "certificate",
            "rules",
            "backups",
        }:
            raise ValueError("Unknown alert source")
        return self
