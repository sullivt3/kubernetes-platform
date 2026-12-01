"""Bounded ConversionReview v1 server. No Kubernetes credentials or outbound calls."""

import copy
import json
import math
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

MAX_BODY = 1024 * 1024
MAX_OBJECTS = 100


def loads(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate keys")
            result[key] = value
        return result

    return json.loads(raw, object_pairs_hook=unique, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))


def scalar(value, schema):
    kind = schema["type"]
    types: dict[str, Any] = {"string": str, "integer": int, "number": (int, float), "boolean": bool}
    if value is None and schema.get("nullable"):
        return True
    if type(value) not in (types[kind] if isinstance(types[kind], tuple) else (types[kind],)):
        return False
    if isinstance(value, float) and not math.isfinite(value):
        return False
    if "enum" in schema and not any(type(value) is type(v) and value == v for v in schema["enum"]):
        return False
    if kind == "string":
        return schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", MAX_BODY)
    if kind in {"integer", "number"}:
        return ("minimum" not in schema or value >= schema["minimum"]) and (
            "maximum" not in schema or value <= schema["maximum"]
        )
    return True


def convert(obj, desired, contract):
    versions = contract["versions"]
    if not isinstance(obj, dict) or obj.get("apiVersion") not in versions or desired not in versions:
        raise ValueError()
    if obj.get("kind") != contract["kind"] or set(obj) - {"apiVersion", "kind", "metadata", "spec", "status"}:
        raise ValueError()
    if not isinstance(obj.get("metadata"), dict):
        raise ValueError()
    if "spec" not in obj and not contract.get("spec_required"):
        return {**copy.deepcopy(obj), "apiVersion": desired}
    if not isinstance(obj.get("spec"), dict):
        raise ValueError()
    source = versions[obj["apiVersion"]]
    if set(obj["spec"]) - set(source["fields"]) or not set(source["required"]).issubset(obj["spec"]):
        raise ValueError()
    for name, value in obj["spec"].items():
        if not scalar(value, source["fields"][name]):
            raise ValueError()
    output = copy.deepcopy(obj)
    if desired != obj["apiVersion"]:
        mapping = contract["mapping"]
        if obj["apiVersion"] != contract["source"]:
            mapping = {value: key for key, value in mapping.items()}
        output["spec"] = {mapping[key]: value for key, value in obj["spec"].items()}
    output["apiVersion"] = desired
    return output


def review(document, contract):
    uid = None
    response: dict[str, Any]
    try:
        if document.get("apiVersion") != "apiextensions.k8s.io/v1" or document.get("kind") != "ConversionReview":
            raise ValueError()
        request = document["request"]
        uid = request["uid"]
        if not isinstance(uid, str) or not 1 <= len(uid) <= 128:
            raise ValueError()
        objects = request["objects"]
        if not isinstance(objects, list) or not 1 <= len(objects) <= MAX_OBJECTS:
            raise ValueError()
        converted = [convert(obj, request["desiredAPIVersion"], contract) for obj in objects]
        response = {"uid": uid, "result": {"status": "Success"}, "convertedObjects": converted}
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        response = {
            "uid": uid,
            "result": {"status": "Failure", "message": "Unsupported conversion input; values withheld"},
        }
    return {"apiVersion": "apiextensions.k8s.io/v1", "kind": "ConversionReview", "response": response}


class Handler(BaseHTTPRequestHandler):
    server_version = "ConversionRuntime"

    def log_message(self, *args):
        pass  # Resource contents, query strings and parser exceptions must never enter logs.

    def do_GET(self):
        self.send_response(200 if urlsplit(self.path).path == "/ready" else 404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        try:
            if (
                urlsplit(self.path).path != "/convert"
                or self.headers.get("Content-Type", "").split(";")[0] != "application/json"
            ):
                raise ValueError()
            length = int(self.headers["Content-Length"])
            if self.headers.get("Transfer-Encoding") or not 0 < length <= MAX_BODY:
                raise ValueError()
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError()
            body = json.dumps(review(loads(raw), cast(Server, self.server).contract), allow_nan=False).encode()
            if len(body) > 2 * MAX_BODY:
                raise ValueError()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (ValueError, TypeError, KeyError, RecursionError, OSError):
            self.send_response(400)
            self.send_header("Content-Length", "0")
            self.end_headers()
        self.close_connection = True


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, contract, context):
        self.contract, self.context = contract, context
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(address, Handler)

    def get_request(self):
        connection, address = self.socket.accept()
        connection.settimeout(5)
        try:
            return self.context.wrap_socket(connection, server_side=True), address
        except (OSError, ssl.SSLError):
            connection.close()
            raise

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, address):
        pass


def main():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain("/tls/tls.crt", "/tls/tls.key")
    contract = loads(Path("/runtime/contract.json").read_bytes())
    Server(("0.0.0.0", 9443), contract, context).serve_forever()


if __name__ == "__main__":
    main()
