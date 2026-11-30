"""Reviewed controls for existing, explicitly scoped Argo CD and Flux installations.

The controller owns delivery. Native platform GitOps never reconciles a binding.
"""

import copy
import hashlib
import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select

from app.core.errors import ConfirmationRequiredError, InvalidStateError, NotFoundError, PlatformError
from app.core.secrets import SealedSecret
from app.modules.auditing import service as audit
from app.modules.cluster_lifecycle.models import ClusterLifecycleState
from app.modules.gitops.models import GitOpsApplication, GitOpsController
from app.modules.kubernetes.client import NotFoundInClusterError, get_json, list_items, send_json
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.kubernetes.service import api_for
from app.modules.organizations.policy import require

MARKER = "platform.kubernetes.io/controller-review"
NAME = r"^[a-z0-9]([-a-z0-9]*[a-z0-9])?$"
SAFE = {
    ("", "ConfigMap", "configmaps"),
    ("", "Secret", "secrets"),
    ("", "Service", "services"),
    ("", "PersistentVolumeClaim", "persistentvolumeclaims"),
    ("", "ResourceQuota", "resourcequotas"),
    ("", "LimitRange", "limitranges"),
    ("apps", "Deployment", "deployments"),
    ("apps", "StatefulSet", "statefulsets"),
    ("apps", "DaemonSet", "daemonsets"),
    ("batch", "Job", "jobs"),
    ("batch", "CronJob", "cronjobs"),
    ("networking.k8s.io", "Ingress", "ingresses"),
    ("networking.k8s.io", "NetworkPolicy", "networkpolicies"),
    ("autoscaling", "HorizontalPodAutoscaler", "horizontalpodautoscalers"),
    ("policy", "PodDisruptionBudget", "poddisruptionbudgets"),
}
BASE = {"argocd": "/apis/argoproj.io/v1alpha1", "flux": "/apis/kustomize.toolkit.fluxcd.io/v1"}
PLURAL = {"argocd": "applications", "flux": "kustomizations"}


class BindingInput(BaseModel):
    engine: Literal["argocd", "flux"]
    namespace: str = Field(pattern=NAME, max_length=63)
    name: str = Field(pattern=NAME, max_length=63)
    target_namespace: str = Field(pattern=NAME, max_length=63)
    confirm: str = Field(max_length=63)


class ActionInput(BaseModel):
    action: Literal["refresh", "sync", "suspend", "resume"]


class ExecuteInput(BaseModel):
    review_id: uuid.UUID
    confirm: str = Field(max_length=63)


def path(row):
    return f"{BASE[row.engine]}/namespaces/{row.namespace}/{PLURAL[row.engine]}/{row.name}"


def bounded(api, endpoint):
    items, truncated = list_items(api, endpoint, max_items=1000)
    if truncated:
        raise InvalidStateError("Controller scope discovery exceeds 1,000 objects; narrow the installation")
    return items


def fingerprint(obj):
    return hashlib.sha256(
        json.dumps(
            {
                "uid": obj["metadata"]["uid"],
                "annotations": obj["metadata"].get("annotations") or {},
                "owners": obj["metadata"].get("ownerReferences") or [],
                "operation": obj.get("operation"),
                "spec": obj.get("spec"),
                "data": obj.get("data"),
                "rules": obj.get("rules"),
                "subjects": obj.get("subjects"),
                "roleRef": obj.get("roleRef"),
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()


def active_cluster(service, principal, cluster_id):
    cluster = service.cluster(principal, cluster_id)
    if cluster.lifecycle_state in {ClusterLifecycleState.DELETED, ClusterLifecycleState.DELETING}:
        raise InvalidStateError("Cluster is being deleted")
    return cluster


def available_namespace(session, cluster_id, namespace):
    if session.scalar(
        select(GitOpsController.id).where(
            GitOpsController.cluster_id == cluster_id, GitOpsController.target_namespace == namespace
        )
    ):
        raise InvalidStateError("This namespace is reserved by an external GitOps controller")


def safe_argo(api, row, obj):
    spec = obj.get("spec", {})
    source = spec.get("source") or {}
    if spec.get("sources") or source.get("plugin") or source.get("chart") or not source.get("repoURL"):
        raise InvalidStateError("Argo integration requires a single Git source without plugins or remote Helm charts")
    if obj["metadata"].get("ownerReferences"):
        raise InvalidStateError("ApplicationSet or another owner controls this Application")
    if row.target_namespace == row.namespace:
        raise InvalidStateError("Argo workload destination must differ from its controller namespace")
    if spec.get("destination") != {"server": "https://kubernetes.default.svc", "namespace": row.target_namespace}:
        raise InvalidStateError("Argo destination must be this cluster and exactly the registered namespace")
    project_name = spec.get("project", "default")
    if not re.fullmatch(NAME, project_name) or project_name == "default":
        raise InvalidStateError("Use a dedicated, restricted AppProject")
    project_path = f"{BASE['argocd']}/namespaces/{row.namespace}/appprojects/{project_name}"
    project = get_json(api, project_path)
    rules = project.get("spec", {})
    allowed = {(g, k) for g, k, _ in SAFE}
    whitelist = rules.get("namespaceResourceWhitelist") or []
    if (
        rules.get("sourceRepos") != [source["repoURL"]]
        or rules.get("destinations") != [spec["destination"]]
        or rules.get("clusterResourceWhitelist")
        or not whitelist
        or any((v.get("group"), v.get("kind")) not in allowed for v in whitelist)
        or rules.get("sourceNamespaces")
        or rules.get("destinationServiceAccounts")
    ):
        raise InvalidStateError(
            "AppProject must allow only this repository, exact destination and explicit supported namespaced kinds"
        )
    options = spec.get("syncPolicy", {}).get("syncOptions", [])
    if "FailOnSharedResource=true" not in options or any(
        v
        not in {
            "FailOnSharedResource=true",
            "ServerSideApply=true",
            "PruneLast=true",
            "RespectIgnoreDifferences=true",
            "ApplyOutOfSyncOnly=true",
        }
        for v in options
    ):
        raise InvalidStateError("Require FailOnSharedResource=true and supported non-forcing sync options")
    if (spec.get("syncPolicy", {}).get("automated") or {}).get("prune") or spec.get("syncPolicy", {}).get(
        "manualDefaults", {}
    ).get("prune"):
        raise InvalidStateError("Controller pruning must be disabled for this integration")
    # Inline Helm values and parameters stay encrypted in reviews and never enter public output.
    return {project_path: fingerprint(project)}


def safe_flux(api, row, obj):
    spec = obj.get("spec", {})
    account = spec.get("serviceAccountName", "")
    source = spec.get("sourceRef", {})
    if (
        row.namespace != row.target_namespace
        or spec.get("targetNamespace") != row.target_namespace
        or not re.fullmatch(NAME, account)
        or spec.get("kubeConfig")
        or spec.get("decryption")
        or spec.get("prune")
        or obj["metadata"].get("ownerReferences")
        or source.get("kind") != "GitRepository"
        or source.get("namespace", row.namespace) != row.namespace
        or not re.fullmatch(NAME, source.get("name", ""))
    ):
        raise InvalidStateError(
            "Flux requires same-namespace GitRepository, target and restricted service account; "
            "remote kubeconfigs, decryption and pruning are disabled"
        )
    source_path = f"/apis/source.toolkit.fluxcd.io/v1/namespaces/{row.namespace}/gitrepositories/{source['name']}"
    source_obj = get_json(api, source_path)
    if source_obj.get("spec", {}).get("include"):
        raise InvalidStateError("Flux repository includes are not supported by the scoped integration")
    dependencies = {source_path: fingerprint(source_obj)}
    sa_path = f"/api/v1/namespaces/{row.namespace}/serviceaccounts/{account}"
    dependencies[sa_path] = fingerprint(get_json(api, sa_path))
    bindings = bounded(api, "/apis/rbac.authorization.k8s.io/v1/rolebindings")
    cluster_bindings = bounded(api, "/apis/rbac.authorization.k8s.io/v1/clusterrolebindings")
    found = False
    for binding in bindings + cluster_bindings:
        subjects = binding.get("subjects", [])
        applies = any(
            (
                s.get("kind") == "ServiceAccount"
                and s.get("name") == account
                and s.get("namespace", binding["metadata"].get("namespace")) == row.namespace
            )
            or (s.get("kind") == "User" and s.get("name") == f"system:serviceaccount:{row.namespace}:{account}")
            or (
                s.get("kind") == "Group"
                and s.get("name")
                in {"system:authenticated", "system:serviceaccounts", f"system:serviceaccounts:{row.namespace}"}
            )
            for s in subjects
        )
        if not applies:
            continue
        ref = binding.get("roleRef", {})
        # Standard authenticated-user discovery is read-only and does not confer workload authority.
        if (
            binding in cluster_bindings
            and ref.get("kind") == "ClusterRole"
            and ref.get("name")
            in {
                "system:discovery",
                "system:basic-user",
                "system:public-info-viewer",
                "system:service-account-issuer-discovery",
                "system:cluster-trust-bundle-discovery",
            }
        ):
            role_path = "/apis/rbac.authorization.k8s.io/v1/clusterroles/" + ref["name"]
            role = get_json(api, role_path)
            for rule in role.get("rules", []):
                reviews = (
                    set(rule.get("apiGroups", [])) <= {"authorization.k8s.io", "authentication.k8s.io"}
                    and set(rule.get("resources", []))
                    <= {"selfsubjectaccessreviews", "selfsubjectrulesreviews", "selfsubjectreviews"}
                    and set(rule.get("verbs", [])) <= {"create"}
                )
                trust = (
                    set(rule.get("apiGroups", [])) == {"certificates.k8s.io"}
                    and set(rule.get("resources", [])) == {"clustertrustbundles"}
                    and set(rule.get("verbs", [])) <= {"get", "list", "watch"}
                )
                if rule.get("resources") and not (reviews or trust):
                    raise InvalidStateError("Default discovery role was expanded; inspect service-account authority")
                if rule.get("nonResourceURLs") and not set(rule.get("verbs", [])) <= {"get"}:
                    raise InvalidStateError("Default discovery role grants non-read authority")
            dependencies[role_path] = fingerprint(role)
            continue
        if (
            binding in cluster_bindings
            or binding["metadata"].get("namespace") != row.namespace
            or ref.get("kind") != "Role"
        ):
            raise InvalidStateError("Flux service account must have only local Role grants")
        role_path = f"/apis/rbac.authorization.k8s.io/v1/namespaces/{row.namespace}/roles/{ref['name']}"
        role = get_json(api, role_path)
        for rule in role.get("rules", []):
            if (
                rule.get("nonResourceURLs")
                or not set(rule.get("verbs", [])) <= {"get", "list", "watch", "create", "update", "patch", "delete"}
                or not rule.get("apiGroups")
                or not rule.get("resources")
                or any((g, r) not in {(g, r) for g, _, r in SAFE} for g in rule["apiGroups"] for r in rule["resources"])
            ):
                raise InvalidStateError(
                    "Flux service-account Roles must grant only supported namespaced workload kinds"
                )
        found = True
        dependencies[role_path] = fingerprint(role)
    if not found:
        raise InvalidStateError("No restricted local RoleBinding was found for Flux impersonation")
    return dependencies


def inspect(api, row):
    obj = get_json(api, path(row))
    if row.uid and obj["metadata"].get("uid") != row.uid:
        raise InvalidStateError("Controller resource was replaced; release its registration after deletion")
    if obj["metadata"].get("deletionTimestamp"):
        raise InvalidStateError("Controller resource is being deleted")
    annotations = obj["metadata"].get("annotations") or {}
    labels = obj["metadata"].get("labels") or {}
    if (
        annotations.get("kplatform.io/gitops-application")
        or annotations.get("argocd.argoproj.io/tracking-id")
        or labels.get("kustomize.toolkit.fluxcd.io/name")
    ):
        raise InvalidStateError("Another reconciler owns this controller definition; manage it through that source")
    dependencies = safe_argo(api, row, obj) if row.engine == "argocd" else safe_flux(api, row, obj)
    return obj, dependencies


def condition_view(status):
    # Messages may contain repository credentials or rendered values; expose enums only.
    allowed_types = {
        "Ready",
        "Reconciling",
        "Stalled",
        "Healthy",
        "ArtifactOutdated",
        "SourceVerified",
        "ComparisonError",
        "SyncError",
        "InvalidSpecError",
        "RepeatedResourceWarning",
        "SharedResourceWarning",
        "ExcludedResourceWarning",
        "OrphanedResourceWarning",
    }
    return [
        {
            "type": c.get("type"),
            "status": c.get("status") if c.get("status") in {"True", "False", "Unknown"} else "Unknown",
        }
        for c in status.get("conditions", [])
        if c.get("type") in allowed_types
    ][:20]


def public(row, obj=None):
    result = {
        "id": row.id,
        "engine": row.engine,
        "namespace": row.namespace,
        "name": row.name,
        "target_namespace": row.target_namespace,
    }
    if obj:
        spec, status = obj.get("spec", {}), obj.get("status", {})
        if row.engine == "argocd":
            result.update(
                suspended=(spec.get("syncPolicy", {}).get("automated") or {}).get("enabled") is False
                or spec.get("syncPolicy", {}).get("automated") is None,
                revision=status.get("sync", {}).get("revision"),
                sync=status.get("sync", {}).get("status"),
                health=status.get("health", {}).get("status"),
                phase=status.get("operationState", {}).get("phase"),
            )
        else:
            result.update(
                suspended=bool(spec.get("suspend")),
                revision=status.get("lastAppliedRevision"),
                conditions=[
                    {"type": c.get("type"), "status": c.get("status"), "reason": c.get("reason")}
                    for c in status.get("conditions", [])
                ][:20],
            )
        result["conditions"] = condition_view(status)
        result["observed_generation"] = status.get("observedGeneration")
        result["generation"] = obj["metadata"].get("generation")
    return result


def discover(service, principal, cluster_id):
    cluster = active_cluster(service, principal, cluster_id)
    api = api_for(service.session, service.secret_store, cluster)
    result = []
    for engine in BASE:
        try:
            for obj in bounded(api, BASE[engine] + "/" + PLURAL[engine]):
                result.append(
                    {
                        "engine": engine,
                        "namespace": obj["metadata"].get("namespace"),
                        "name": obj["metadata"].get("name"),
                        "target_namespace": obj.get("spec", {}).get("destination", {}).get("namespace")
                        if engine == "argocd"
                        else obj.get("spec", {}).get("targetNamespace"),
                        "uid": obj["metadata"].get("uid"),
                    }
                )
        except NotFoundInClusterError:
            continue
    return result


def register(service, principal, cluster_id, body):
    require(principal, "organization.manage")
    cluster = active_cluster(service, principal, cluster_id)
    service.session.refresh(cluster, with_for_update=True)
    if body.confirm != body.name:
        raise ConfirmationRequiredError("Repeat the controller resource name to register its authority")
    available_namespace(service.session, cluster.id, body.target_namespace)
    if service.session.scalar(
        select(GitOpsApplication.id).where(
            GitOpsApplication.cluster_id == cluster.id,
            GitOpsApplication.configuration["namespace"].as_string() == body.target_namespace,
        )
    ):
        raise InvalidStateError("Remove native GitOps applications before assigning this namespace to a controller")
    row = GitOpsController(
        organization_id=cluster.organization_id,
        project_id=cluster.project_id,
        cluster_id=cluster.id,
        engine=body.engine,
        namespace=body.namespace,
        name=body.name,
        target_namespace=body.target_namespace,
        uid="",
    )
    api = api_for(service.session, service.secret_store, cluster)
    obj, _ = inspect(api, row)
    row.uid = obj["metadata"]["uid"]
    # Registrations do not adopt retained native resources.
    for group, _, resource in SAFE:
        version = {"apps": "v1", "batch": "v1", "networking.k8s.io": "v1", "autoscaling": "v2", "policy": "v1"}.get(
            group, "v1"
        )
        endpoint = (
            f"/apis/{group}/{version}" if group else "/api/v1"
        ) + f"/namespaces/{body.target_namespace}/{resource}"
        try:
            for item in bounded(api, endpoint):
                if item["metadata"].get("annotations", {}).get("kplatform.io/gitops-application"):
                    raise InvalidStateError("Retained native GitOps resources still reserve this namespace")
        except NotFoundInClusterError:
            continue
    service.session.add(row)
    service.session.flush()
    audit.record(
        service.session,
        principal=principal,
        action="gitops.controller.register",
        resource_type="gitops_controller",
        resource_id=row.id,
        details={"engine": row.engine, "namespace": row.target_namespace},
    )
    service.session.commit()
    return public(row, obj)


def binding(service, principal, cluster_id, binding_id):
    cluster = active_cluster(service, principal, cluster_id)
    row = service.session.scalar(
        select(GitOpsController).where(GitOpsController.id == binding_id, GitOpsController.cluster_id == cluster_id)
    )
    if row is None:
        raise NotFoundError("Controller registration not found")
    return cluster, row


def status(service, principal, cluster_id, binding_id):
    cluster, row = binding(service, principal, cluster_id, binding_id)
    api = api_for(service.session, service.secret_store, cluster)
    try:
        obj, _ = inspect(api, row)
        result = public(row, obj)
        if row.engine == "flux":
            source_name = obj["spec"]["sourceRef"]["name"]
            source = get_json(
                api, f"/apis/source.toolkit.fluxcd.io/v1/namespaces/{row.namespace}/gitrepositories/{source_name}"
            )
            result["source"] = {
                "name": source_name,
                "revision": source.get("status", {}).get("artifact", {}).get("revision"),
                "conditions": condition_view(source.get("status", {})),
            }
        return result
    except PlatformError:
        return {
            **public(row),
            "unavailable": True,
            "error": "Controller missing, unreachable or scope no longer valid; inspect the installation",
        }


def patch(api, endpoint, changes, dry_run=False):
    try:
        return send_json(
            api,
            "PATCH",
            endpoint,
            params={"dryRun": "All"} if dry_run else None,
            body=changes,
            content_type="application/json-patch+json",
        )
    except PlatformError:
        raise InvalidStateError(
            "Controller update was rejected; refresh status and review again. Raw API details withheld"
        ) from None


def unshared_source(api, row, source_name):
    def matches(reference, namespace):
        return (
            reference.get("kind") == "GitRepository"
            and reference.get("name") == source_name
            and reference.get("namespace", namespace) == row.namespace
        )

    for other in bounded(api, BASE["flux"] + "/kustomizations"):
        if (
            matches(other.get("spec", {}).get("sourceRef", {}), other["metadata"].get("namespace"))
            and other["metadata"].get("uid") != row.uid
        ):
            raise InvalidStateError("Source refresh requires an unshared GitRepository")
    for endpoint in ("/apis/helm.toolkit.fluxcd.io/v2/helmreleases", "/apis/source.toolkit.fluxcd.io/v1/helmcharts"):
        try:
            consumers = bounded(api, endpoint)
        except NotFoundInClusterError:
            continue
        for consumer in consumers:
            spec = consumer.get("spec", {})
            reference = (
                spec.get("sourceRef", {})
                if consumer["kind"] == "HelmChart"
                else spec.get("chart", {}).get("spec", {}).get("sourceRef", {})
            )
            if matches(reference, consumer["metadata"].get("namespace")):
                raise InvalidStateError("Source refresh requires a GitRepository without Helm consumers")
    for other in bounded(api, "/apis/source.toolkit.fluxcd.io/v1/gitrepositories"):
        if other["metadata"].get("namespace") == row.namespace and any(
            v.get("repository", {}).get("name") == source_name for v in other.get("spec", {}).get("include", [])
        ):
            raise InvalidStateError("Source refresh requires a GitRepository without include consumers")


def review(service, principal, cluster_id, binding_id, body):
    require(principal, "organization.manage")
    cluster, row = binding(service, principal, cluster_id, binding_id)
    api = api_for(service.session, service.secret_store, cluster)
    obj, dependencies = inspect(api, row)
    endpoint = path(row)
    if row.engine == "flux" and body.action == "refresh":
        source = obj["spec"]["sourceRef"]
        unshared_source(api, row, source["name"])
        dependencies[endpoint] = fingerprint(obj)
        endpoint = f"/apis/source.toolkit.fluxcd.io/v1/namespaces/{row.namespace}/gitrepositories/{source['name']}"
        obj = get_json(api, endpoint)
    desired = copy.deepcopy(obj)
    action = body.action
    spec = desired.setdefault("spec", {})
    annotations = desired["metadata"].setdefault("annotations", {})
    review_id = uuid.uuid4()
    revision = None
    if row.engine == "argocd":
        if obj.get("operation") or obj.get("status", {}).get("operationState", {}).get("phase") in {
            "Running",
            "Terminating",
        }:
            raise InvalidStateError("Wait for the active Argo operation before requesting another action")
        if action == "refresh":
            annotations["argocd.argoproj.io/refresh"] = "hard"
        elif action in {"suspend", "resume"}:
            policy = spec.setdefault("syncPolicy", {})
            policy["automated"] = {**(policy.get("automated") or {}), "enabled": action == "resume"}
        else:
            sync = obj.get("status", {}).get("sync", {})
            revision = sync.get("revision", "")
            if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision) or sync.get("comparedTo", {}).get(
                "source"
            ) != spec.get("source"):
                raise InvalidStateError("Refresh Argo comparison first; sync requires an observed immutable Git commit")
            if not public(row, obj)["suspended"]:
                raise InvalidStateError("Suspend automatic sync before reviewing an explicit Argo sync")
            desired["operation"] = {
                "initiatedBy": {"username": "kubernetes-platform"},
                "sync": {"revision": revision, "prune": False, "syncStrategy": {"apply": {}}},
            }
    else:
        if action in {"suspend", "resume"}:
            spec["suspend"] = action == "suspend"
        else:
            if spec.get("suspend"):
                raise InvalidStateError("Resume Flux before requesting reconciliation")
            annotations["reconcile.fluxcd.io/requestedAt"] = str(review_id)
    annotations[MARKER] = str(review_id)
    changes = [
        {"op": "test", "path": "/metadata/uid", "value": obj["metadata"]["uid"]},
        {"op": "test", "path": "/metadata/resourceVersion", "value": obj["metadata"]["resourceVersion"]},
        {"op": "add", "path": "/metadata/annotations", "value": annotations},
    ]
    if desired["spec"] != obj["spec"]:
        changes.append({"op": "replace", "path": "/spec", "value": spec})
    if desired.get("operation") != obj.get("operation"):
        changes.append({"op": "add", "path": "/operation", "value": desired["operation"]})
    patch(api, endpoint, changes, dry_run=True)
    sealed = service.secret_store.seal(
        json.dumps(
            {"endpoint": endpoint, "changes": changes, "fingerprint": fingerprint(obj), "dependencies": dependencies}
        ).encode()
    )
    saved = CustomResourceReview(
        id=review_id,
        organization_id=row.organization_id,
        project_id=row.project_id,
        cluster_id=cluster_id,
        created_by=principal.subject,
        specification={
            "category": "gitops_controller",
            "gitops_controller": str(row.id),
            "action": action,
            "revision": revision,
        },
        key_id=sealed.key_id,
        ciphertext=sealed.ciphertext,
        expires_at=datetime.now(UTC) + timedelta(minutes=15),
    )
    service.session.add(saved)
    audit.record(
        service.session,
        principal=principal,
        action="gitops.controller.review",
        resource_type="gitops_controller",
        resource_id=row.id,
        details={"action": action, "revision": revision, "review_id": str(saved.id)},
    )
    service.session.commit()
    return {
        "id": saved.id,
        "expires_at": saved.expires_at,
        "action": action,
        "revision": revision,
        "name": row.name,
        "dry_run": True,
        "controller_delegated": True,
        "prune": False,
    }


def execute(service, principal, cluster_id, binding_id, body):
    require(principal, "organization.manage")
    cluster, row = binding(service, principal, cluster_id, binding_id)
    saved = service.session.scalar(
        select(CustomResourceReview)
        .where(CustomResourceReview.id == body.review_id, CustomResourceReview.cluster_id == cluster_id)
        .with_for_update()
    )
    if (
        saved is None
        or saved.created_by != principal.subject
        or saved.specification.get("gitops_controller") != str(row.id)
    ):
        raise NotFoundError("Controller review not found")
    if body.confirm != row.name:
        raise ConfirmationRequiredError("Repeat the controller resource name")
    if saved.result:
        return saved.result
    if saved.expires_at < datetime.now(UTC):
        raise InvalidStateError("Controller review expired; review again")
    api = api_for(service.session, service.secret_store, cluster)
    obj, dependencies = inspect(api, row)
    payload = json.loads(service.secret_store.unseal(SealedSecret(saved.key_id, saved.ciphertext)))
    if payload["endpoint"] != path(row):
        unshared_source(api, row, obj["spec"]["sourceRef"]["name"])
        dependencies[path(row)] = fingerprint(obj)
        obj = get_json(api, payload["endpoint"])
    if obj["metadata"].get("annotations", {}).get(MARKER) != str(saved.id):
        if dependencies != payload["dependencies"] or fingerprint(obj) != payload["fingerprint"]:
            raise InvalidStateError("Controller or authority changed after review; review again")
        # Controllers update status frequently. Test the current resourceVersion at the
        # final write, after verifying the reviewed configuration remains identical.
        latest = get_json(api, payload["endpoint"])
        if fingerprint(latest) != payload["fingerprint"]:
            raise InvalidStateError("Controller changed while validating authority; review again")
        changes = copy.deepcopy(payload["changes"])
        changes[1]["value"] = latest["metadata"]["resourceVersion"]
        patch(api, payload["endpoint"], changes)
    saved.result = {
        "accepted": True,
        "controller_delegated": True,
        "action": saved.specification["action"],
        "revision": saved.specification.get("revision"),
    }
    audit.record(
        service.session,
        principal=principal,
        action="gitops.controller." + saved.specification["action"],
        resource_type="gitops_controller",
        resource_id=row.id,
        details=saved.result,
    )
    service.session.commit()
    return saved.result


def release(service, principal, cluster_id, binding_id, confirm):
    require(principal, "organization.manage")
    cluster, row = binding(service, principal, cluster_id, binding_id)
    if confirm != row.name:
        raise ConfirmationRequiredError("Repeat the controller resource name")
    api = api_for(service.session, service.secret_store, cluster)
    try:
        get_json(api, path(row))
    except NotFoundInClusterError:
        audit.record(
            service.session,
            principal=principal,
            action="gitops.controller.release",
            resource_type="gitops_controller",
            resource_id=row.id,
            details={"namespace": row.target_namespace},
        )
        service.session.delete(row)
        service.session.commit()
        return {"removed": True}
    raise InvalidStateError(
        "Delete the controller resource through its owning installation first; "
        "namespace reservation remains until it is absent"
    )
