"""Reviewed generated conversion services; configuration of the CRD stays separate."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from pydantic import ConfigDict, Field

from app.core.errors import ConflictError, InvalidStateError, NotFoundError, ValidationFailedError
from app.core.secrets import SealedSecret
from app.modules.auditing import service as audit
from app.modules.conversion_runtime import server
from app.modules.custom_workflows.rollout import fingerprint as bound_deployment_hash
from app.modules.kubernetes import crd_operations as crd
from app.modules.kubernetes import reviewed_operations as tasks
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.kubernetes.custom_resources import BASE, DNS, optional, request
from app.modules.kubernetes.custom_resources import fingerprint as resource_hash
from app.modules.workloads.summaries import deployment_rollout
from app.orchestration.workflow import OperationTarget, StepDefinition, WorkflowDefinition, workflow_registry

CATEGORY = "conversion_service"
WORKFLOW = "cluster.crd.conversion_service"
OWNER = "kplatform.io/converter-cluster"
DEFINITION = "kplatform.io/converter-definition"
REVISION = "kplatform.io/converter-revision"
DEFAULT_IMAGE = "docker.io/library/python@sha256:9ef1a599f863231c3d91e941389bfdc4a2d6070557243d54df1a4e57015b960e"
PYTHON_IMAGE = r"^docker\.io/library/python@sha256:[a-f0-9]{64}$"


class ServiceInput(crd.ReviewedDefinition):
    model_config = ConfigDict(extra="forbid")
    action: Literal["install", "scale", "rotate", "rollback", "remove"] = "install"
    namespace: str = Field(default="default", pattern=DNS, max_length=63)
    service_name: str = Field(pattern=DNS, max_length=40)
    source_version: str = Field(default="", max_length=63)
    target_version: str = Field(default="", max_length=63)
    mapping: dict[str, str] = Field(default_factory=dict, max_length=32)
    image: str = Field(default=DEFAULT_IMAGE, max_length=253)
    replicas: int = Field(default=2, ge=1, le=3)
    timeout_seconds: int = Field(default=180, ge=30, le=600)
    rollback_review_id: uuid.UUID | None = None
    orphan_cleanup: bool = False
    cleanup_review_id: uuid.UUID | None = None


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def source():
    return Path(server.__file__).read_text()


def fingerprint(obj):
    # Dry-run Service IP allocation is provisional; bind service behavior and its real UID instead.
    if obj and obj.get("kind") == "Service":
        obj = copy.deepcopy(obj)
        obj.get("spec", {}).pop("clusterIP", None)
        obj.get("spec", {}).pop("clusterIPs", None)
    return resource_hash(obj)


def compile_contract(definition, source_version, target_version, mapping):
    versions = {v["name"]: v for v in definition["spec"]["versions"]}
    if source_version == target_version or set(versions) != {source_version, target_version}:
        raise ValidationFailedError("Select the two declared versions; additional versions need a separate converter")
    contracts: dict[str, Any] = {}
    shapes: list[dict[str, Any]] = []
    for name in (source_version, target_version):
        root = versions[name].get("schema", {}).get("openAPIV3Schema", {})
        if set(root) - {"type", "properties", "required", "description"} or root.get("type") != "object":
            raise ValidationFailedError("Only explicit structural object schemas are supported")
        props = root.get("properties", {})
        if set(props) - {"apiVersion", "kind", "metadata", "spec", "status"} or "spec" not in props:
            raise ValidationFailedError("Only spec-field conversion with unchanged metadata/status is supported")
        shape = copy.deepcopy(root)
        shape.pop("description", None)
        shape["properties"].pop("spec")
        shapes.append(shape)
        spec = props["spec"]
        if (
            set(spec) - {"type", "properties", "required", "description", "additionalProperties"}
            or spec.get("type") != "object"
            or spec.get("additionalProperties") not in (None, False)
        ):
            raise ValidationFailedError("Spec must declare a bounded object of scalar fields")
        fields = spec.get("properties", {})
        if not 1 <= len(fields) <= 32:
            raise ValidationFailedError("Declare between one and 32 scalar spec fields")
        supported = {
            "type",
            "description",
            "nullable",
            "enum",
            "minimum",
            "maximum",
            "minLength",
            "maxLength",
            "default",
        }
        normalized = {}
        for field, schema in fields.items():
            if (
                not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,62}", field)
                or schema.get("type") not in {"string", "integer", "number", "boolean"}
                or set(schema) - supported
            ):
                raise ValidationFailedError("Only named scalar fields and supported scalar constraints are supported")
            normalized[field] = {k: v for k, v in schema.items() if k != "description"}
            if "default" in schema and not server.scalar(schema["default"], normalized[field]):
                raise ValidationFailedError("Schema default does not satisfy its scalar constraints")
        required = spec.get("required", [])
        if not set(required).issubset(fields):
            raise ValidationFailedError("Required fields must be declared")
        contracts[definition["spec"]["group"] + "/" + name] = {"fields": normalized, "required": sorted(required)}
    first, second = contracts.values()
    if (
        shapes[0] != shapes[1]
        or set(mapping) != set(first["fields"])
        or set(mapping.values()) != set(second["fields"])
        or len(set(mapping.values())) != len(mapping)
    ):
        raise ValidationFailedError("Provide an explicit complete bijection; non-spec schemas must be identical")
    if any(first["fields"][key] != second["fields"][value] for key, value in mapping.items()) or {
        mapping[k] for k in first["required"]
    } != set(second["required"]):
        raise ValidationFailedError(
            "Mapped types, constraints, defaults and requiredness must match; lossy conversions are refused"
        )
    return {
        "format": 1,
        "spec_required": "spec" in root.get("required", []),
        "kind": definition["spec"]["names"]["kind"],
        "source": definition["spec"]["group"] + "/" + source_version,
        "versions": contracts,
        "mapping": mapping,
    }


def deployment_hash(obj):
    # Generated objects have no UID during review; identity is checked separately at every write/wait.
    value = copy.deepcopy(obj)
    value["metadata"].pop("uid", None)
    return bound_deployment_hash(value)


def key_bytes(key):
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()


def certificates(namespace, name, existing=None):
    now = datetime.now(UTC)
    if existing:
        ca = x509.load_pem_x509_certificate(existing["ca_pem"].encode())
        ca_key = serialization.load_pem_private_key(existing["ca_key"].encode(), password=None)
        if not isinstance(ca_key, rsa.RSAPrivateKey):
            raise InvalidStateError("Unsupported CA key")
        if ca.not_valid_after_utc < now + timedelta(days=91):
            raise InvalidStateError("CA renewal requires a parallel new service and separately reviewed CRD cutover")
    else:
        ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Kubernetes Platform conversion CA")])
        ca = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(subject)
            .public_key(ca_key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=5))
            .not_valid_after(now + timedelta(days=365))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256())
        )
    leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    leaf = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name + "." + namespace + ".svc")]))
        .issuer_name(ca.subject)
        .public_key(leaf_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=90))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName(name + "." + namespace + ".svc"),
                    x509.DNSName(name + "." + namespace + ".svc.cluster.local"),
                ]
            ),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .add_extension(x509.KeyUsage(True, False, True, False, False, False, False, False, False), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    return {
        "ca_pem": ca.public_bytes(serialization.Encoding.PEM).decode(),
        "ca_key": key_bytes(ca_key),
        "tls.crt": leaf.public_bytes(serialization.Encoding.PEM).decode(),
        "tls.key": key_bytes(leaf_key),
        "expires_at": leaf.not_valid_after_utc.isoformat(),
        "ca_expires_at": ca.not_valid_after_utc.isoformat(),
    }


def paths(namespace, name):
    return {
        "deployment": f"/apis/apps/v1/namespaces/{namespace}/deployments/{name}",
        "service": f"/api/v1/namespaces/{namespace}/services/{name}",
    }


def owned(obj, cluster_id, definition_uid):
    labels = obj.get("metadata", {}).get("labels", {})
    if (
        labels.get(OWNER) != str(cluster_id)
        or labels.get(DEFINITION) != definition_uid
        or obj["metadata"].get("deletionTimestamp")
    ):
        raise InvalidStateError("Generated service ownership changed; existing resources are never adopted")


def payload_for(service, cluster, review_id):
    row = service.session.get(CustomResourceReview, uuid.UUID(review_id))
    if (
        not row
        or row.cluster_id != cluster.id
        or row.specification.get("category") != CATEGORY
        or not row.specification.get("approved")
    ):
        raise NotFoundError("Generated converter revision is unavailable")
    return json.loads(service.secret_store.unseal(SealedSecret(row.key_id, row.ciphertext)))


def active(service, cluster, api, definition, namespace, name, cleanup_review_id=None):
    path = paths(namespace, name)
    live = optional(api, path["deployment"])
    if live is None:
        if not cleanup_review_id:
            raise NotFoundError("Converter Deployment absent; select the interrupted install review for cleanup")
        revision = str(cleanup_review_id)
        prior = payload_for(service, cluster, revision)
        live = clean(prior["deployment"])
    else:
        owned(live, cluster.id, definition["metadata"]["uid"])
        revision = live["metadata"].get("annotations", {}).get(REVISION)
    payload = payload_for(service, cluster, revision)
    if (
        payload["namespace"] != namespace
        or payload["service_name"] != name
        or payload["uid"] != definition["metadata"]["uid"]
        or payload["name"] != definition["metadata"]["name"]
    ):
        raise InvalidStateError("Generated service revision binding changed")
    original_review = service.session.get(CustomResourceReview, uuid.UUID(revision))
    recorded = original_review.specification.get("progress", {})
    cleanup_unacknowledged_deployment = (
        str(cleanup_review_id) == revision
        and recorded.get("deployment", {}).get("attempted")
        and not recorded.get("deployment", {}).get("uid")
    )
    if (
        live["metadata"].get("uid")
        and recorded.get("deployment", {}).get("uid") != live["metadata"]["uid"]
        and not cleanup_unacknowledged_deployment
    ):
        raise ConflictError("Recorded converter Deployment identity changed")
    # Deployment controller revision counters are the sole extra volatile annotation.
    if deployment_hash(live) != deployment_hash(payload["deployment"]):
        raise ConflictError("Generated Deployment was edited outside its approved lifecycle")
    svc = optional(api, path["service"])
    if svc is None:
        if not cleanup_review_id:
            raise NotFoundError("Converter Service absent; select its install review for cleanup")
        svc = clean(payload["service"])
    else:
        owned(svc, cluster.id, payload["uid"])
    cleanup_unacknowledged_service = (
        str(cleanup_review_id) == revision
        and recorded.get("service", {}).get("attempted")
        and not recorded.get("service", {}).get("uid")
    )
    if (
        svc["metadata"].get("uid")
        and recorded.get("service", {}).get("uid") != svc["metadata"]["uid"]
        and not cleanup_unacknowledged_service
    ):
        raise ConflictError("Recorded converter Service identity changed")
    if fingerprint(svc) != fingerprint(payload["service"]):
        raise ConflictError("Generated Service changed")
    return live, svc, payload, revision


def references(api, namespace, name):
    values = request(api, "GET", BASE, params={"limit": 1000})
    if values.get("metadata", {}).get("continue") or len(values.get("items", [])) > 1000:
        raise InvalidStateError("Incomplete CRD inventory prevents safe service removal")
    return [
        d["metadata"]["name"]
        for d in values.get("items", [])
        if (
            d.get("spec", {})
            .get("conversion", {})
            .get("webhook", {})
            .get("clientConfig", {})
            .get("service", {})
            .get("namespace")
            == namespace
            and d.get("spec", {})
            .get("conversion", {})
            .get("webhook", {})
            .get("clientConfig", {})
            .get("service", {})
            .get("name")
            == name
        )
    ]


def known_assets(service, payload):
    row = service.session.get(CustomResourceReview, uuid.UUID(payload["revision"]))
    state = row.specification.get("progress", {})
    result = dict(state.get("retained_asset_uids", {}))
    for index, item in enumerate(payload["create_assets"]):
        if state.get("asset_" + str(index), {}).get("uid"):
            result[item["path"]] = state["asset_" + str(index)]["uid"]
    return result


def metadata(name, namespace, cluster_id, uid, revision):
    return {
        "name": name,
        "namespace": namespace,
        "labels": {OWNER: str(cluster_id), DEFINITION: uid, "kplatform.io/converter-service": name},
        "annotations": {REVISION: revision},
    }


def manifests(cluster, definition, body, revision, contract, tls):
    suffix = revision.replace("-", "")[:12]
    asset = body.service_name + "-" + suffix
    meta = metadata(body.service_name, body.namespace, cluster.id, definition["metadata"]["uid"], revision)
    asset_meta = {**meta, "name": asset}
    config = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": asset_meta,
        "immutable": True,
        "data": {"server.py": source(), "contract.json": json.dumps(contract, sort_keys=True)},
    }
    secret = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": asset_meta,
        "immutable": True,
        "type": "kubernetes.io/tls",
        "data": {k: base64.b64encode(tls[k].encode()).decode() for k in ("tls.crt", "tls.key")},
    }
    labels = {**meta["labels"], "kplatform.io/converter-service": body.service_name}
    deployment = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": meta,
        "spec": {
            "replicas": body.replicas,
            "selector": {"matchLabels": labels},
            "strategy": {"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": 0, "maxSurge": 1}},
            "template": {
                "metadata": {"labels": labels},
                "spec": {
                    "automountServiceAccountToken": False,
                    "securityContext": {
                        "runAsNonRoot": True,
                        "runAsUser": 65532,
                        "runAsGroup": 65532,
                        "fsGroup": 65532,
                        "seccompProfile": {"type": "RuntimeDefault"},
                    },
                    "containers": [
                        {
                            "name": "converter",
                            "image": body.image,
                            "imagePullPolicy": "IfNotPresent",
                            "command": ["python3", "-I", "-B", "/runtime/server.py"],
                            "ports": [{"name": "https", "containerPort": 9443, "protocol": "TCP"}],
                            "securityContext": {
                                "allowPrivilegeEscalation": False,
                                "readOnlyRootFilesystem": True,
                                "capabilities": {"drop": ["ALL"]},
                            },
                            "resources": {
                                "requests": {"cpu": "10m", "memory": "32Mi"},
                                "limits": {"memory": "128Mi", "cpu": "200m"},
                            },
                            "readinessProbe": {
                                "httpGet": {"scheme": "HTTPS", "path": "/ready", "port": "https"},
                                "periodSeconds": 3,
                            },
                            "volumeMounts": [
                                {"name": "runtime", "mountPath": "/runtime", "readOnly": True},
                                {"name": "tls", "mountPath": "/tls", "readOnly": True},
                            ],
                        }
                    ],
                    "volumes": [
                        {"name": "runtime", "configMap": {"name": asset}},
                        {"name": "tls", "secret": {"secretName": asset, "defaultMode": 288}},
                    ],
                },
            },
        },
    }
    svc = {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": meta,
        "spec": {
            "selector": labels,
            "ports": [{"name": "https", "port": 443, "targetPort": "https", "protocol": "TCP"}],
        },
    }
    # Hash JSON wire content, without Python aliases affecting YAML normalization.
    return tuple(json.loads(json.dumps(obj)) for obj in (config, secret, deployment, svc))


def clean(obj):
    value = copy.deepcopy(obj)
    value.pop("status", None)
    if value.get("kind") == "Service":
        value.get("spec", {}).pop("clusterIP", None)
        value.get("spec", {}).pop("clusterIPs", None)
    for key in ("uid", "resourceVersion", "creationTimestamp", "managedFields", "generation"):
        value["metadata"].pop(key, None)
    return value


def review(service, principal, cluster_id, body):
    if body.orphan_cleanup:
        from app.modules.organizations.policy import require

        require(principal, "organization.manage")
        require(principal, "clusters.write")
        if body.action != "remove":
            raise ValidationFailedError("Orphan cleanup only permits reviewed removal")
        cluster, api = service.api(principal, cluster_id)
        if optional(api, BASE + "/" + body.name) is not None:
            api.close()
            raise InvalidStateError("Definition still exists; use its ordinary converter lifecycle")
        definition = {"metadata": {"name": body.name, "uid": body.expected_uid}}
    else:
        cluster, api, definition = crd.baseline(service, principal, cluster_id, body)
    try:
        namespace = request(api, "GET", "/api/v1/namespaces/" + body.namespace)
        if (
            namespace["metadata"].get("deletionTimestamp")
            or body.namespace.startswith("kube-")
            or body.namespace == "kplatform-monitoring"
        ):
            raise InvalidStateError("Choose an active non-system converter namespace")
        revision = str(uuid.uuid4())
        path = paths(body.namespace, body.service_name)
        old = None
        if body.action == "install":
            if optional(api, path["deployment"]) or optional(api, path["service"]):
                raise ConflictError("Generated service name is already in use")
            if not re.fullmatch(PYTHON_IMAGE, body.image):
                raise ValidationFailedError("Use a reviewed digest-pinned docker.io/library/python image")
            contract = compile_contract(definition, body.source_version, body.target_version, body.mapping)
            tls = certificates(body.namespace, body.service_name)
            config, secret, deployment, svc = manifests(cluster, definition, body, revision, contract, tls)
            assets = [
                (f"/api/v1/namespaces/{body.namespace}/configmaps", config),
                (f"/api/v1/namespaces/{body.namespace}/secrets", secret),
            ]
        else:
            live, svc, old, previous = active(
                service,
                cluster,
                api,
                definition,
                body.namespace,
                body.service_name,
                body.cleanup_review_id if body.action == "remove" else None,
            )
            contract, tls = old["contract"], old["tls"]
            # Schema/identity edits require a new parallel converter, not implicit behavior changes.
            versions = list(contract["versions"])
            if body.action != "remove" and (
                compile_contract(definition, versions[0].split("/")[1], versions[1].split("/")[1], contract["mapping"])
                != contract
            ):
                raise ConflictError("Definition schemas changed; install a separately reviewed converter")
            deployment, assets = clean(live), []
            if body.action == "remove":
                if references(api, body.namespace, body.service_name):
                    raise InvalidStateError("A CRD still references this service; cut over conversion first")
            elif body.action == "scale":
                deployment["spec"]["replicas"] = body.replicas
            elif body.action == "rotate":
                tls = certificates(body.namespace, body.service_name, tls)
                template_body = body.model_copy(update={"image": old["image"], "replicas": live["spec"]["replicas"]})
                config, secret, generated, _ = manifests(cluster, definition, template_body, revision, contract, tls)
                deployment["spec"]["template"] = generated["spec"]["template"]
                assets = [
                    (f"/api/v1/namespaces/{body.namespace}/configmaps", config),
                    (f"/api/v1/namespaces/{body.namespace}/secrets", secret),
                ]
            elif body.action == "rollback":
                if not body.rollback_review_id:
                    raise ValidationFailedError("Select an explicit earlier installed revision")
                rollback = payload_for(service, cluster, str(body.rollback_review_id))
                installed_review = service.session.get(CustomResourceReview, body.rollback_review_id)
                if not installed_review.specification.get("progress", {}).get("deployment", {}).get("done"):
                    raise InvalidStateError("Rollback requires an accepted installed revision")
                if (
                    rollback["uid"] != old["uid"]
                    or rollback["namespace"] != body.namespace
                    or rollback["service_name"] != body.service_name
                    or rollback["contract"] != contract
                    or rollback["tls"]["ca_pem"] != tls["ca_pem"]
                    or datetime.fromisoformat(rollback["tls"]["expires_at"]) <= datetime.now(UTC)
                ):
                    raise InvalidStateError("Rollback must retain definition, contract and CA with a valid certificate")
                for item in rollback["assets"]:
                    actual = request(api, "GET", item["path"])
                    if fingerprint(actual) != item["hash"]:
                        raise ConflictError("Retained rollback assets changed")
                deployment["spec"] = copy.deepcopy(rollback["deployment"]["spec"])
                tls = rollback["tls"]
            deployment["metadata"].setdefault("annotations", {})[REVISION] = revision
        expected_deployment, expected_service = copy.deepcopy(deployment), copy.deepcopy(svc)
        prepared = []
        for collection, obj in assets:
            planned = request(api, "POST", collection, body=obj, params={"dryRun": "All", "fieldValidation": "Strict"})
            if fingerprint(planned) != fingerprint(obj):
                raise InvalidStateError("Admission changed generated runtime assets")
            prepared.append(
                {
                    "collection": collection,
                    "path": collection + "/" + obj["metadata"]["name"],
                    "desired": clean(planned),
                    "hash": fingerprint(planned),
                }
            )
        if body.action != "remove":
            if old is None:
                svc = clean(
                    request(
                        api,
                        "POST",
                        f"/api/v1/namespaces/{body.namespace}/services",
                        body=svc,
                        params={"dryRun": "All", "fieldValidation": "Strict"},
                    )
                )
                deployment = clean(
                    request(
                        api,
                        "POST",
                        f"/apis/apps/v1/namespaces/{body.namespace}/deployments",
                        body=deployment,
                        params={"dryRun": "All", "fieldValidation": "Strict"},
                    )
                )
            else:
                deployment["metadata"]["resourceVersion"] = live["metadata"]["resourceVersion"]
                deployment = clean(
                    request(
                        api,
                        "PUT",
                        path["deployment"],
                        body=deployment,
                        params={"dryRun": "All", "fieldValidation": "Strict"},
                    )
                )
        if body.action != "remove":
            check_defaults(deployment, expected_deployment)
            check_defaults(svc, expected_service)
        retained = (
            prepared
            if prepared
            else (rollback["assets"] if body.action == "rollback" else old["assets"] if old else [])
        )
        pinned_assets = {}
        if not prepared and old and body.action != "remove":
            retained_source = rollback if body.action == "rollback" else old
            expected_uids = known_assets(service, retained_source)
            for item in retained:
                current = request(api, "GET", item["path"])
                owned(current, cluster.id, body.expected_uid)
                if (
                    not expected_uids.get(item["path"])
                    or current["metadata"]["uid"] != expected_uids[item["path"]]
                    or fingerprint(current) != item["hash"]
                ):
                    raise ConflictError("Recorded converter asset identity/content changed")
                pinned_assets[item["path"]] = current["metadata"]["uid"]
        removal = []
        if body.action == "remove":
            for kind in ("configmaps", "secrets"):
                collection = f"/api/v1/namespaces/{body.namespace}/{kind}"
                listing = request(
                    api,
                    "GET",
                    collection,
                    params={
                        "limit": 1000,
                        "labelSelector": (
                            f"{OWNER}={cluster.id},{DEFINITION}={body.expected_uid},"
                            f"kplatform.io/converter-service={body.service_name}"
                        ),
                    },
                )
                if listing.get("metadata", {}).get("continue") or len(listing.get("items", [])) > 1000:
                    raise InvalidStateError("Incomplete converter asset inventory")
                for obj in listing.get("items", []):
                    obj = {"apiVersion": "v1", "kind": "ConfigMap" if kind == "configmaps" else "Secret", **obj}
                    owned(obj, cluster.id, body.expected_uid)
                    binding = payload_for(service, cluster, obj["metadata"]["annotations"][REVISION])
                    target = collection + "/" + obj["metadata"]["name"]
                    known = known_assets(service, binding).get(target)
                    if known is not None and known != obj["metadata"]["uid"]:
                        raise ConflictError("Recorded removal asset was replaced")
                    if binding["service_name"] != body.service_name or not any(
                        x["path"] == target and x["hash"] == fingerprint(obj) for x in binding["assets"]
                    ):
                        raise ConflictError("Converter asset revision binding changed")
                    removal.append({"path": target, "uid": obj["metadata"]["uid"], "hash": fingerprint(obj)})
        payload = {
            "name": body.name,
            "uid": body.expected_uid,
            "definition_hash": body.expected_hash,
            "orphan_cleanup": body.orphan_cleanup,
            "namespace": body.namespace,
            "namespace_uid": namespace["metadata"]["uid"],
            "service_name": body.service_name,
            "revision": revision,
            "previous": previous if old else None,
            "action": body.action,
            "contract": contract,
            "source": source()
            if prepared
            else (rollback["source"] if body.action == "rollback" else old["source"] if old else ""),
            "tls": tls,
            "image": deployment["spec"]["template"]["spec"]["containers"][0]["image"],
            "deployment": deployment,
            "service": svc,
            "assets": retained,
            "create_assets": prepared,
            "remove_assets": removal,
            "asset_uids": pinned_assets,
            "before": {"deployment": deployment_hash(live), "service": fingerprint(svc)} if old else None,
            "deployment_uid": live["metadata"].get("uid") if old else None,
            "service_uid": svc["metadata"].get("uid") if old else None,
            "timeout": body.timeout_seconds,
        }
        return tasks.persist(
            service,
            principal,
            cluster,
            CATEGORY,
            body.name,
            payload,
            {
                "action": body.action,
                "namespace": body.namespace,
                "service_name": body.service_name,
                "image": payload["image"],
                "revision": revision,
                "previous_revision": payload["previous"],
                "source_sha256": hashlib.sha256(payload["source"].encode()).hexdigest(),
                "contract_sha256": digest(contract),
                "replicas": deployment["spec"]["replicas"],
                "certificate_expires_at": tls["expires_at"],
                "ca_expires_at": tls["ca_expires_at"],
                "notice": (
                    "Service deployment only; CRD configuration requires a separate review. "
                    "Accepted resources remain on failure."
                ),
            },
            review_id=uuid.UUID(revision),
        )
    finally:
        api.close()


def guard(ctx):
    api, payload, state = tasks.access(ctx, CATEGORY)
    definition = optional(api, BASE + "/" + payload["name"])
    if payload.get("orphan_cleanup"):
        if definition is not None:
            raise ConflictError("Definition reappeared after orphan cleanup review")
    else:
        if definition is None:
            raise ConflictError("Definition was removed after converter review")
        crd.check_ownership(definition, ctx.params.cluster_id)
        if definition["metadata"]["uid"] != payload["uid"] or fingerprint(definition) != payload["definition_hash"]:
            raise ConflictError("Definition changed after converter review")
    namespace = request(api, "GET", "/api/v1/namespaces/" + payload["namespace"])
    if namespace["metadata"]["uid"] != payload["namespace_uid"] or namespace["metadata"].get("deletionTimestamp"):
        raise ConflictError("Converter namespace changed")
    if payload["action"] == "remove":
        for key, path in paths(payload["namespace"], payload["service_name"]).items():
            if payload[key + "_uid"] is None and optional(api, path) is not None:
                raise ConflictError("Previously absent converter resource appeared after cleanup review")
    return api, payload, state.get("progress", {})


def item_hash(obj):
    return deployment_hash(obj) if obj.get("kind") == "Deployment" else fingerprint(obj)


def write_item(ctx, key, collection, desired, before=None, uid=None):
    """Durable per-resource write intent; ambiguous absent results require fresh review."""
    api, payload, state = guard(ctx)
    path = collection + "/" + desired["metadata"]["name"]
    expected = item_hash(desired)
    current = optional(api, path)
    prior = state.get(key, {})
    if current:
        owned(current, ctx.params.cluster_id, payload["uid"])
        if (uid and current["metadata"]["uid"] != uid) or (
            prior.get("uid") and current["metadata"]["uid"] != prior["uid"]
        ):
            raise ConflictError("Generated resource was replaced")
        if item_hash(current) == expected:
            tasks.progress(ctx, **{key: {"attempted": True, "uid": current["metadata"]["uid"], "done": True}})
            return current
    if prior.get("attempted"):
        raise InvalidStateError("Earlier write acceptance is uncertain or changed; create a fresh review")
    if (before is None and current) or (before is not None and (not current or item_hash(current) != before)):
        raise ConflictError("Converter resource changed after review or name is occupied")
    with ctx.db() as session:
        row = session.get(CustomResourceReview, ctx.params.review_id)
        if row.expires_at < datetime.now(UTC):
            raise InvalidStateError("Review expired before this resource was written")
    body = copy.deepcopy(desired)
    if current:
        body["metadata"]["resourceVersion"] = current["metadata"]["resourceVersion"]
        from app.modules.custom_workflows.rollout import preserve_revision

        preserve_revision(body, current)
    method, target = ("PUT", path) if current else ("POST", collection)
    planned = request(api, method, target, body=body, params={"dryRun": "All", "fieldValidation": "Strict"})
    if item_hash(planned) != expected:
        raise ConflictError("Admission changed the reviewed converter resources")
    guard(ctx)
    tasks.progress(ctx, **{key: {"attempted": True, **({"uid": current["metadata"]["uid"]} if current else {})}})
    result = request(api, method, target, body=body, params={"fieldValidation": "Strict"})
    if item_hash(result) != expected:
        raise ConflictError("Accepted converter " + key + " differs; retained for investigation")
    tasks.progress(ctx, **{key: {"attempted": True, "uid": result["metadata"]["uid"], "done": True}})
    return result


def deploy(ctx):
    api, payload, state = guard(ctx)
    if payload["action"] == "remove":
        return remove(ctx)
    for index, item in enumerate(payload["create_assets"]):
        write_item(ctx, "asset_" + str(index), item["collection"], item["desired"])
    _, _, updated = guard(ctx)
    expected_assets = dict(payload.get("asset_uids", {}))
    for index, item in enumerate(payload["create_assets"]):
        expected_assets[item["path"]] = updated["asset_" + str(index)]["uid"]
    retained_ids = {}
    for item in payload["assets"]:
        current = request(api, "GET", item["path"])
        owned(current, ctx.params.cluster_id, payload["uid"])
        if fingerprint(current) != item["hash"] or current["metadata"]["uid"] != expected_assets.get(item["path"]):
            raise ConflictError("Converter assets changed or were replaced")
        retained_ids[item["path"]] = current["metadata"]["uid"]
    tasks.progress(ctx, retained_asset_uids=retained_ids)
    path = paths(payload["namespace"], payload["service_name"])
    before = payload["before"] or {}
    write_item(
        ctx,
        "service",
        path["service"].rsplit("/", 1)[0],
        payload["service"],
        before.get("service"),
        payload["service_uid"],
    )
    if not state.get("started_at"):
        tasks.progress(ctx, started_at=datetime.now(UTC).isoformat())
    write_item(
        ctx,
        "deployment",
        path["deployment"].rsplit("/", 1)[0],
        payload["deployment"],
        before.get("deployment"),
        payload["deployment_uid"],
    )
    return {"accepted": True, "service": payload["service_name"], "namespace": payload["namespace"]}


def wait(ctx):
    api, payload, state = guard(ctx)
    if payload["action"] == "remove":
        result = {"status": "RemovalRequested", "conversion_configuration_changed": False}
        ctx.set_result(result)
        return result
    path = paths(payload["namespace"], payload["service_name"])
    started = datetime.fromisoformat(state["started_at"])
    while True:
        _, _, state = guard(ctx)
        live = request(api, "GET", path["deployment"])
        if live["metadata"]["uid"] != state["deployment"]["uid"] or deployment_hash(live) != deployment_hash(
            payload["deployment"]
        ):
            raise ConflictError("Generated Deployment changed during readiness wait")
        summary = (
            deployment_rollout(live)
            if live.get("status", {}).get("observedGeneration", 0) >= live["metadata"]["generation"]
            else {"state": "progressing"}
        )
        if summary["state"] == "complete":
            config = {
                "strategy": "Webhook",
                "webhook": {
                    "clientConfig": {
                        "service": {"namespace": payload["namespace"], "name": payload["service_name"], "port": 443},
                        "caBundle": base64.b64encode(payload["tls"]["ca_pem"].encode()).decode(),
                    }
                },
            }
            if crd.check_service(api, config) != state["service"]["uid"]:
                raise ConflictError("Generated Service was replaced")
            result = {
                "status": "ServiceReady",
                "service": payload["service_name"],
                "namespace": payload["namespace"],
                "revision": payload["revision"],
                "conversion_configuration_changed": False,
                "notice": "Readiness does not prove business conversion; separately configure and probe the CRD",
            }
            ctx.set_result(result)
            return result
        if summary["state"] == "failed" or (datetime.now(UTC) - started).total_seconds() >= payload["timeout"]:
            raise InvalidStateError(
                "Generated converter rollout failed or timed out; retained resources require investigation"
            )
        time.sleep(2)


def remove(ctx):
    api, payload, _ = guard(ctx)
    targets = [
        (path, payload[key + "_uid"], payload["before"][key])
        for key, path in paths(payload["namespace"], payload["service_name"]).items()
        if payload[key + "_uid"] is not None
    ]
    targets += [(x["path"], x["uid"], x["hash"]) for x in payload["remove_assets"]]
    for path, uid, expected_hash in targets:
        guard(ctx)
        if references(api, payload["namespace"], payload["service_name"]):
            raise InvalidStateError("CRD reference prevents converter removal")
        live = optional(api, path)
        if live is None:
            continue
        owned(live, ctx.params.cluster_id, payload["uid"])
        if live["metadata"]["uid"] != uid or item_hash(live) != expected_hash:
            raise ConflictError("Converter removal target identity changed")
        request(
            api,
            "DELETE",
            path,
            body={
                "apiVersion": "v1",
                "kind": "DeleteOptions",
                "preconditions": {"uid": uid, "resourceVersion": live["metadata"]["resourceVersion"]},
            },
        )
    return {"removal_requested": True}


def reveal(service, principal, cluster_id, review_id):
    from app.modules.organizations.policy import require

    require(principal, "organization.manage")
    cluster = service.cluster(principal, cluster_id)
    row = service.session.get(CustomResourceReview, review_id)
    if (
        not row
        or row.cluster_id != cluster.id
        or row.created_by != principal.subject
        or row.specification.get("category") != CATEGORY
    ):
        raise NotFoundError("Converter review not found")
    payload = json.loads(service.secret_store.unseal(SealedSecret(row.key_id, row.ciphertext)))
    audit.record(
        service.session,
        principal=principal,
        action="conversion_service.source.reveal",
        resource_type="review",
        resource_id=row.id,
    )
    service.session.commit()
    return {
        "source": payload["source"],
        "contract": payload["contract"],
        "ca_pem": payload["tls"]["ca_pem"],
        "namespace": payload["namespace"],
        "service_name": payload["service_name"],
        "path": "/convert",
        "port": 443,
        "source_sha256": hashlib.sha256(payload["source"].encode()).hexdigest(),
        "image": payload["image"],
    }


workflow_registry.register(
    WorkflowDefinition(
        type=WORKFLOW,
        title="Manage generated CRD converter",
        description="Deploy a reviewed bounded converter separately from CRD configuration.",
        params_model=tasks.ReviewedParams,
        destructive=True,
        plan=lambda _: [
            StepDefinition("deploy", "Apply reviewed converter service resources", tasks.safe_step(deploy)),
            StepDefinition("ready", "Verify generated service readiness", tasks.safe_step(wait)),
        ],
        target=lambda p: OperationTarget("cluster", str(p.cluster_id), p.cluster_name),
    )
)


def check_defaults(planned, desired):
    """Accept Kubernetes defaults, while refusing injected runtime behavior."""
    a, b = clean(planned), clean(desired)
    if a["kind"] == "Deployment":
        from app.modules.custom_workflows.rollout import REVISION as controller_revision

        for obj in (a, b):
            annotations = obj["metadata"].get("annotations", {})
            annotations.pop(controller_revision, None)
        defaults: dict[str, Any] = {"progressDeadlineSeconds": 600, "revisionHistoryLimit": 10, "minReadySeconds": 0}
        for key, value in defaults.items():
            if key not in b["spec"] and a["spec"].get(key) == value:
                a["spec"].pop(key)
        pod = a["spec"]["template"]["spec"]
        original = b["spec"]["template"]["spec"]
        defaults = {
            "restartPolicy": "Always",
            "dnsPolicy": "ClusterFirst",
            "schedulerName": "default-scheduler",
            "terminationGracePeriodSeconds": 30,
            "enableServiceLinks": True,
            "preemptionPolicy": "PreemptLowerPriority",
            "serviceAccountName": "default",
            "serviceAccount": "default",
        }
        for key, value in defaults.items():
            if key not in original and pod.get(key) == value:
                pod.pop(key)
        for container, before in zip(pod.get("containers", []), original["containers"], strict=True):
            for key, value in {
                "terminationMessagePath": "/dev/termination-log",
                "terminationMessagePolicy": "File",
            }.items():
                if key not in before and container.get(key) == value:
                    container.pop(key)
            for key in ("readinessProbe",):
                for field, value in {"timeoutSeconds": 1, "successThreshold": 1, "failureThreshold": 3}.items():
                    if field not in before[key] and container[key].get(field) == value:
                        container[key].pop(field)
        for volume, before in zip(pod.get("volumes", []), original["volumes"], strict=True):
            for key in ("configMap", "secret"):
                if (
                    key in volume
                    and key in before
                    and "defaultMode" not in before[key]
                    and volume[key].get("defaultMode") == 420
                ):
                    volume[key].pop("defaultMode")
        for obj in (a, b):
            if obj["spec"]["template"].get("metadata", {}).get("creationTimestamp") is None:
                obj["spec"]["template"].get("metadata", {}).pop("creationTimestamp", None)
    elif a["kind"] == "Service":
        for key in (
            "clusterIP",
            "clusterIPs",
            "ipFamilies",
            "ipFamilyPolicy",
            "internalTrafficPolicy",
            "sessionAffinity",
            "type",
        ):
            if key not in b["spec"]:
                a["spec"].pop(key, None)
    if fingerprint(a) != fingerprint(b):
        raise InvalidStateError("Admission changes generated runtime behavior; review cannot proceed")


def inventory(service, principal, cluster_id):
    cluster, api = service.api(principal, cluster_id)
    try:
        listing = request(
            api,
            "GET",
            "/apis/apps/v1/deployments",
            params={"limit": 1000, "labelSelector": OWNER + "=" + str(cluster.id)},
        )
        if listing.get("metadata", {}).get("continue") or len(listing.get("items", [])) > 1000:
            raise InvalidStateError("Generated converter inventory is incomplete")
        result = []
        for deployment in listing.get("items", []):
            if deployment.get("metadata", {}).get("labels", {}).get(OWNER) != str(cluster.id):
                continue
            revision = deployment.get("metadata", {}).get("annotations", {}).get(REVISION)
            payload = payload_for(service, cluster, revision)
            owned(deployment, cluster.id, payload["uid"])
            missing = optional(api, BASE + "/" + payload["name"]) is None
            result.append(
                {
                    "namespace": payload["namespace"],
                    "service_name": payload["service_name"],
                    "definition": payload["name"],
                    "definition_uid": payload["uid"],
                    "definition_hash": payload["definition_hash"],
                    "orphaned": missing,
                    "revision": revision,
                    "certificate_expires_at": payload["tls"]["expires_at"],
                    "ca_expires_at": payload["tls"]["ca_expires_at"],
                }
            )
        return {"items": result}
    finally:
        api.close()
