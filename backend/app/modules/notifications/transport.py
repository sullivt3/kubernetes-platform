"""Bounded direct-IP transports; TLS retains the reviewed hostname, never redirects."""

from __future__ import annotations

import http.client
import ipaddress
import json
import smtplib
import socket
import ssl
from email.message import EmailMessage
from urllib.parse import urlsplit

from app.core.config import Environment, get_settings
from app.core.errors import ValidationFailedError


class DeliveryError(Exception):
    def __init__(self, code: str, *, retryable: bool = False, uncertain: bool = False):
        super().__init__(code)
        self.code, self.retryable, self.uncertain = code, retryable, uncertain


def permitted(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return False
    return ip.is_global or any(
        ip in ipaddress.ip_network(net)
        for net in get_settings().notification_allowed_cidrs
        if ip.version == ipaddress.ip_network(net).version
    )


def resolve(host: str, port: int) -> list[str]:
    try:
        values = sorted({str(row[4][0]) for row in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)})
    except (OSError, UnicodeError):
        raise ValidationFailedError("The notification host could not be resolved") from None
    if not values or len(values) > 16 or not all(permitted(value) for value in values):
        raise ValidationFailedError("Notification destination is outside the deployment's approved network trust")
    return values


def tls_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    if get_settings().notification_ca_file:
        context.load_verify_locations(cafile=get_settings().notification_ca_file)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def connect(config: dict) -> socket.socket:
    # No hostname resolution at send time and no environment proxy handling.
    if not config["addresses"] or not all(permitted(ip) for ip in config["addresses"]):
        raise DeliveryError("network_trust_changed")
    for address in config["addresses"]:
        try:
            return socket.create_connection((address, config["port"]), timeout=10)
        except OSError:
            continue
    raise DeliveryError("connection_failed", retryable=True)


def verify(config: dict) -> None:
    """TLS/SMTP handshake only: review never delivers a message or HTTP request."""
    client = None
    try:
        if config["kind"] == "email":
            client = smtp(config)
            client.noop()
        else:
            with connect(config) as sock, tls_context().wrap_socket(sock, server_hostname=config["host"]):
                pass
    except DeliveryError:
        raise ValidationFailedError("Destination transport verification failed") from None
    except (OSError, ssl.SSLError, smtplib.SMTPException):
        raise ValidationFailedError("Destination transport verification failed") from None
    finally:
        if client:
            client.close()


class PinnedSMTP(smtplib.SMTP):
    _host: str


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, config: dict):
        self.config = config
        self.verified_context = tls_context()
        super().__init__(config["host"], config["port"], timeout=10, context=self.verified_context)

    def connect(self) -> None:
        sock = connect(self.config)
        try:
            self.sock = self.verified_context.wrap_socket(sock, server_hostname=self.config["host"])
        except Exception:
            sock.close()
            raise


def smtp(config: dict) -> smtplib.SMTP:
    plain = config["tls"] == "test_plain"
    settings = get_settings()
    if plain and (
        not settings.notification_allow_test_smtp
        or settings.environment not in {Environment.DEVELOPMENT, Environment.TEST}
        or not all(ipaddress.ip_address(ip).is_loopback for ip in config["addresses"])
    ):
        raise DeliveryError("test_transport_disabled")
    client = PinnedSMTP(timeout=10, local_hostname="kubernetes-platform")
    try:
        client._host = config["host"]
        sock = connect(config)
        if config["tls"] == "implicit":
            sock = tls_context().wrap_socket(sock, server_hostname=config["host"])
        client.sock = sock
        code, _ = client.getreply()
        if code != 220:
            raise DeliveryError("smtp_greeting_rejected", retryable=400 <= code < 500)
        client.ehlo()
        if config["tls"] == "starttls":
            client.starttls(context=tls_context())
            client.ehlo()
        if config.get("auth"):
            auth = config["auth"]
            client.login(auth["username"], auth["password"])
        return client
    except Exception:
        client.close()
        raise


def deliver(config: dict, payload: dict, message_id: str) -> None:
    submitted = False
    client = None
    try:
        if config["kind"] == "email":
            client = smtp(config)
            message = EmailMessage()
            message["From"], message["To"] = config["sender"], config["recipient"]
            message["Subject"] = f"[Kubernetes Platform] {payload['status']} · {payload['severity']}"
            message["Message-ID"] = f"<{message_id}@{config['sender'].rsplit('@', 1)[1]}>"
            message.set_content(json.dumps(payload, indent=2))
            submitted = True
            refused = client.sendmail(config["sender"], [config["recipient"]], message.as_bytes())
            if refused:
                raise DeliveryError("smtp_recipient_rejected")
        else:
            parsed = urlsplit(config["url"])
            connection = PinnedHTTPSConnection(config)
            try:
                headers = {
                    "Content-Type": "application/json",
                    "Idempotency-Key": message_id,
                    "User-Agent": "Kubernetes-Platform-Notifications/1",
                }
                if config.get("auth"):
                    headers["Authorization"] = "Bearer " + config["auth"]
                submitted = True
                connection.request("POST", parsed.path or "/", json.dumps(payload), headers)
                response = connection.getresponse()
                if not 200 <= response.status < 300:
                    raise DeliveryError("webhook_rejected", retryable=response.status == 429 or response.status >= 500)
                # Do not read/log arbitrary response bodies or follow redirects.
            finally:
                connection.close()
    except DeliveryError:
        raise
    except smtplib.SMTPResponseException as exc:
        raise DeliveryError("smtp_rejected", retryable=400 <= exc.smtp_code < 500) from None
    except ssl.SSLError:
        raise DeliveryError("tls_verification_failed") from None
    except (OSError, smtplib.SMTPException, http.client.HTTPException):
        raise DeliveryError(
            "delivery_unconfirmed" if submitted else "connection_failed", retryable=not submitted, uncertain=submitted
        ) from None
    finally:
        if client:
            client.close()
