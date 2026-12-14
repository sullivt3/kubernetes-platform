"""List-row summaries and rollout logic for workload kinds (pure functions over raw JSON)."""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from typing import Any

from app.modules.kubernetes.views import pod_view

Obj = dict[str, Any]
REDACTED = "<redacted>"
LAST_APPLIED = "kubectl.kubernetes.io/last-applied-configuration"


def _meta(obj: Obj) -> Obj:
    return obj.get("metadata") or {}


def _images(template: Obj | None) -> list[str]:
    spec = ((template or {}).get("spec")) or {}
    return [c.get("image") for c in spec.get("containers") or []]


def _owner(obj: Obj) -> str | None:
    owner = next(iter(_meta(obj).get("ownerReferences") or []), None)
    return f"{owner['kind']}/{owner['name']}" if owner else None


def _base(obj: Obj) -> Obj:
    meta = _meta(obj)
    return {
        "name": meta.get("name"),
        "namespace": meta.get("namespace"),
        "uid": meta.get("uid"),
        "resource_version": meta.get("resourceVersion"),
        "owners": meta.get("ownerReferences") or [],
        "created": meta.get("creationTimestamp"),
        "labels": meta.get("labels") or {},
    }


# --------------------------------------------------------------------------- rollouts


def deployment_rollout(dep: Obj) -> Obj:
    """Rollout state, mirroring `kubectl rollout status`."""
    meta, spec, status = _meta(dep), dep.get("spec") or {}, dep.get("status") or {}
    desired = spec.get("replicas", 1)
    updated = status.get("updatedReplicas", 0)
    available = status.get("availableReplicas", 0)
    total = status.get("replicas", 0)
    conditions = {c.get("type"): c for c in status.get("conditions") or []}
    progressing = conditions.get("Progressing", {})
    if spec.get("paused"):
        return {"state": "paused", "message": "Rollout is paused"}
    if progressing.get("reason") == "ProgressDeadlineExceeded":
        return {"state": "failed", "message": progressing.get("message") or "Progress deadline exceeded"}
    if (status.get("observedGeneration") or 0) < (meta.get("generation") or 0):
        return {"state": "progressing", "message": "Waiting for the controller to observe the new spec"}
    if updated < desired:
        return {"state": "progressing", "message": f"{updated} of {desired} replicas updated"}
    if total > updated:
        return {"state": "progressing", "message": f"{total - updated} old replica(s) pending termination"}
    if available < updated:
        return {"state": "progressing", "message": f"{available} of {updated} updated replicas available"}
    return {"state": "complete", "message": f"{available} of {desired} replicas available"}


def statefulset_rollout(sts: Obj) -> Obj:
    """Observed StatefulSet state, including OnDelete and partitioned rolling updates.

    ``waiting`` means the controller has finished what its strategy allows on its own:
    OnDelete waits for Pods to be deleted, a partition holds lower ordinals back.
    """
    meta, spec, status = _meta(sts), sts.get("spec") or {}, sts.get("status") or {}
    desired = spec.get("replicas", 1)
    ready = status.get("readyReplicas", 0)
    updated = status.get("updatedReplicas", 0)
    strategy = spec.get("updateStrategy") or {}
    if (status.get("observedGeneration") or 0) < (meta.get("generation") or 0):
        return {"state": "progressing", "message": "Waiting for the controller to observe the new spec"}
    pending = bool(status.get("updateRevision")) and status.get("currentRevision") != status.get("updateRevision")
    if pending and strategy.get("type") == "OnDelete":
        return {
            "state": "waiting",
            "message": f"OnDelete: {updated} of {desired} pods run the current template; "
            "delete the remaining pods to replace them",
        }
    partition = (strategy.get("rollingUpdate") or {}).get("partition") or 0
    if pending and partition > 0:
        target = max(desired - partition, 0)
        if updated < target:
            message = f"{updated} of {target} pods at or above ordinal {partition} updated"
            return {"state": "progressing", "message": message}
        if ready >= desired:
            return {
                "state": "waiting",
                "message": f"Partition {partition}: ordinals {partition} and above are updated; "
                f"{min(partition, desired)} lower ordinal(s) keep the previous template",
            }
    elif pending:
        return {"state": "progressing", "message": f"{updated} of {desired} pods updated"}
    if ready < desired:
        return {"state": "progressing", "message": f"{ready} of {desired} pods ready"}
    return {"state": "complete", "message": f"{ready} of {desired} pods ready"}


def daemonset_rollout(ds: Obj) -> Obj:
    """Observed DaemonSet state; the desired count follows eligible nodes, not replicas."""
    meta, spec, status = _meta(ds), ds.get("spec") or {}, ds.get("status") or {}
    desired = status.get("desiredNumberScheduled", 0)
    updated = status.get("updatedNumberScheduled", 0)
    available = status.get("numberAvailable", 0)
    misscheduled = status.get("numberMisscheduled", 0)
    if (status.get("observedGeneration") or 0) < (meta.get("generation") or 0):
        return {"state": "progressing", "message": "Waiting for the controller to observe the new spec"}
    if desired == 0:
        return {
            "state": "waiting",
            "message": "No node currently admits this DaemonSet; check its node selector, "
            "affinity and tolerations against node labels and taints",
        }
    if updated < desired and (spec.get("updateStrategy") or {}).get("type") == "OnDelete":
        return {
            "state": "waiting",
            "message": f"OnDelete: {updated} of {desired} pods run the current template; "
            "delete the remaining pods to replace them",
        }
    suffix = f"; {misscheduled} pod(s) run on nodes that no longer match" if misscheduled else ""
    if updated < desired:
        return {"state": "progressing", "message": f"{updated} of {desired} pods updated{suffix}"}
    if available < desired:
        return {"state": "progressing", "message": f"{available} of {desired} pods available{suffix}"}
    return {"state": "complete", "message": f"{available} of {desired} pods available{suffix}"}


LB_PROGRESS_REASONS = {"EnsuringLoadBalancer", "EnsuredLoadBalancer", "UpdatedLoadBalancer"}
LB_FAILED_REASONS = {"SyncLoadBalancerFailed", "CreatingLoadBalancerFailed", "UpdateLoadBalancerFailed"}
# Seconds a LoadBalancer Service may wait without address or controller events before it is
# reported as having no load-balancer implementation (an explanation, never an installation).
LB_CONTROLLER_GRACE_SECONDS = 120
SHOWN_ADDRESSES = 20


def _parse_time(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _pod_ready(pod: Obj) -> bool:
    conditions = (pod.get("status") or {}).get("conditions") or []
    return any(c.get("type") == "Ready" and c.get("status") == "True" for c in conditions)


def service_exposure(
    service: Obj,
    pods: list[Obj] | None,
    slices: list[Obj] | None,
    events: list[Obj] | None,
    now: datetime | None = None,
) -> Obj:
    """Observed reachability of a Service: selected Pods, endpoints and assigned addresses.

    ``pods`` are the Pods its selector matches, ``slices`` its EndpointSlices and ``events``
    its own events; ``None`` means that read failed, which is reported as unknown rather than
    empty. Nothing here tests DNS, routing or connectivity.
    """
    meta, spec, status = _meta(service), service.get("spec") or {}, service.get("status") or {}
    name, namespace = meta.get("name"), meta.get("namespace")
    svc_type = spec.get("type") or "ClusterIP"
    selector = spec.get("selector") or {}
    headless = spec.get("clusterIP") == "None"
    ports = spec.get("ports") or []
    result: Obj = {
        "type": svc_type,
        "headless": headless,
        "dns": f"{name}.{namespace}.svc",
        "selector": selector,
        "ports": [
            {
                "name": p.get("name"),
                "port": p.get("port"),
                "target_port": p.get("targetPort", p.get("port")),
                "protocol": p.get("protocol", "TCP"),
                "node_port": p.get("nodePort"),
            }
            for p in ports
        ],
    }
    if svc_type == "ExternalName":
        target = spec.get("externalName")
        message = f"DNS for {name}.{namespace}.svc returns a CNAME to {target}; no endpoints, ports or proxying"
        result.update(
            selection={"state": "not_applicable", "message": "ExternalName Services do not select Pods"},
            endpoints={"state": "not_applicable", "message": message},
            address={"state": "external_name", "addresses": [target] if target else [], "message": message},
        )
        return result

    # Pods matched by the selector.
    selection: Obj = {"pods": [], "count": 0, "ready": 0, "missing_target_ports": []}
    if not selector:
        selection.update(
            state="manual",
            message="No selector: Kubernetes does not manage this Service's endpoints from Pods. "
            "They must be supplied as EndpointSlices (YAML), which the platform does not create.",
        )
    elif pods is None:
        selection.update(state="unknown", message="Pods could not be read; selector matches are not known")
    else:
        ready = [p for p in pods if _pod_ready(p)]
        rendered = ", ".join(f"{k}={v}" for k, v in selector.items())
        selection.update(
            count=len(pods),
            ready=len(ready),
            pods=[
                {
                    "name": _meta(p).get("name"),
                    "uid": _meta(p).get("uid"),
                    "ready": _pod_ready(p),
                    "phase": (p.get("status") or {}).get("phase"),
                }
                for p in sorted(pods, key=lambda p: _meta(p).get("name") or "")[:SHOWN_ADDRESSES]
            ],
        )
        if not pods:
            selection.update(
                state="none",
                message=f"No Pod in {namespace} has the labels {rendered}; the Service has no endpoints until one does",
            )
        elif not ready:
            selection.update(
                state="not_ready",
                message=f"{len(pods)} Pod(s) match but none is ready (starting, or failing readiness checks)",
            )
        else:
            selection.update(state="ready", message=f"{len(ready)} of {len(pods)} selected Pod(s) ready")
        if pods:
            names = {
                port.get("name")
                for pod in pods
                for c in (pod.get("spec") or {}).get("containers") or []
                for port in c.get("ports") or []
                if port.get("name")
            }
            selection["missing_target_ports"] = sorted(
                {
                    str(p["targetPort"])
                    for p in ports
                    if isinstance(p.get("targetPort"), str) and p["targetPort"] not in names
                }
            )
    result["selection"] = selection

    # Endpoints published by the EndpointSlice controller (or by hand for selectorless Services).
    if slices is None:
        result["endpoints"] = {"state": "unknown", "message": "EndpointSlices could not be read"}
    else:
        ready_addresses: list[str] = []
        not_ready = terminating = 0
        for item in slices:
            for endpoint in item.get("endpoints") or []:
                conditions = endpoint.get("conditions") or {}
                if conditions.get("terminating") is True:
                    terminating += 1
                elif conditions.get("ready") is False:
                    not_ready += 1
                else:
                    ready_addresses.extend(endpoint.get("addresses") or [])
        if ready_addresses:
            state, message = "ready", f"{len(ready_addresses)} ready endpoint address(es) receive traffic"
        elif not_ready or terminating:
            state, message = "not_ready", "Endpoints exist but none is ready, so connections have nowhere to go"
        else:
            state = "none"
            message = "No endpoints: connections to this Service fail" + (
                "" if selector else " until EndpointSlices are supplied"
            )
        result["endpoints"] = {
            "state": state,
            "message": message,
            "ready": len(ready_addresses),
            "not_ready": not_ready,
            "terminating": terminating,
            "addresses": ready_addresses[:SHOWN_ADDRESSES],
        }

    # Assigned addresses: cluster IP, node ports and load-balancer ingress.
    cluster_ips = [ip for ip in spec.get("clusterIPs") or [spec.get("clusterIP")] if ip and ip != "None"]
    node_ports = [p.get("nodePort") for p in ports if p.get("nodePort")]
    external_ips = list(spec.get("externalIPs") or [])
    address: Obj = {"cluster_ips": cluster_ips, "node_ports": node_ports, "external_ips": external_ips}
    if headless:
        address.update(
            state="headless",
            addresses=[],
            message=f"No virtual IP: DNS for {name}.{namespace}.svc returns the ready Pod addresses directly",
        )
    elif not cluster_ips:
        address.update(state="pending", addresses=[], message="No cluster IP has been assigned yet")
    elif svc_type == "LoadBalancer":
        ingress = (status.get("loadBalancer") or {}).get("ingress") or []
        assigned = [i.get("ip") or i.get("hostname") for i in ingress if i.get("ip") or i.get("hostname")]
        address["load_balancer_class"] = spec.get("loadBalancerClass")
        if assigned:
            address.update(state="assigned", addresses=assigned, message=f"Load balancer address {', '.join(assigned)}")
        else:
            failed = [e for e in events or [] if e.get("reason") in LB_FAILED_REASONS]
            progress = [e for e in events or [] if e.get("reason") in LB_PROGRESS_REASONS]
            created = _parse_time(meta.get("creationTimestamp"))
            age = ((now or datetime.now(UTC)) - created).total_seconds() if created else None
            if failed:
                address.update(
                    state="failed",
                    addresses=[],
                    message=f"The load-balancer controller reported {failed[0].get('reason')}: "
                    f"{failed[0].get('message')}",
                )
            elif progress:
                address.update(
                    state="pending", addresses=[], message="The load-balancer controller is provisioning an address"
                )
            elif events is not None and age is not None and age > LB_CONTROLLER_GRACE_SECONDS:
                address.update(
                    state="no_controller",
                    addresses=[],
                    message=f"No external address after {int(age)} s and no load-balancer controller events. "
                    "Clusters without a cloud provider integration or a load-balancer implementation "
                    "(for example MetalLB) leave LoadBalancer Services pending; the platform does not install one."
                    + (f" Node ports {', '.join(map(str, node_ports))} still work." if node_ports else ""),
                )
            else:
                address.update(
                    state="pending",
                    addresses=[],
                    message="Waiting for a load-balancer controller to assign an external address"
                    + ("" if events is not None else " (events could not be read)"),
                )
    elif svc_type == "NodePort":
        address.update(
            state="assigned",
            addresses=cluster_ips,
            message=f"Cluster IP {', '.join(cluster_ips)}; node port(s) {', '.join(map(str, node_ports)) or 'pending'} "
            "on every node's address, where node firewalls allow",
        )
    else:
        address.update(
            state="assigned",
            addresses=cluster_ips,
            message=f"Reachable inside the cluster at {', '.join(cluster_ips)} and {name}.{namespace}.svc",
        )
    result["address"] = address
    return result


def services_selecting(services: list[Obj], labels: dict[str, str]) -> list[Obj]:
    """Services whose non-empty selector matches ``labels`` (a Pod template's labels)."""
    return [
        {
            "name": _meta(s).get("name"),
            "uid": _meta(s).get("uid"),
            "type": (s.get("spec") or {}).get("type") or "ClusterIP",
            "headless": (s.get("spec") or {}).get("clusterIP") == "None",
        }
        for s in sorted(services, key=lambda s: _meta(s).get("name") or "")
        if (sel := (s.get("spec") or {}).get("selector") or {}) and all(labels.get(k) == v for k, v in sel.items())
    ]


def job_outcome(job: Obj) -> Obj:
    """Observed Job outcome. Accepting a Job is not success: only Kubernetes conditions are.

    ``pending`` covers the delay before the Job controller records a start; ``running``
    includes retries between attempts and a decided-but-finishing outcome.
    """
    spec, status = job.get("spec") or {}, job.get("status") or {}
    conditions = {c.get("type"): c for c in status.get("conditions") or [] if c.get("status") == "True"}
    succeeded, failed, active = status.get("succeeded", 0), status.get("failed", 0), status.get("active", 0)
    completions = spec.get("completions", 1)
    backoff = spec.get("backoffLimit", 6)
    if "Complete" in conditions:
        return {"state": "succeeded", "message": f"{succeeded} of {completions} completion(s) succeeded"}
    if "Failed" in conditions:
        condition = conditions["Failed"]
        reason = condition.get("reason") or "Failed"
        if reason == "BackoffLimitExceeded":
            message = f"Retry limit reached: {failed} failed Pod(s) with backoffLimit {backoff}"
        elif reason == "DeadlineExceeded":
            message = f"Active deadline of {spec.get('activeDeadlineSeconds')}s exceeded"
        else:
            message = condition.get("message") or reason
        return {"state": "failed", "reason": reason, "message": message}
    if "FailureTarget" in conditions:
        reason = conditions["FailureTarget"].get("reason") or "Failed"
        return {
            "state": "running",
            "reason": reason,
            "message": f"Failure decided ({reason}); remaining Pods are terminating",
        }
    if "SuccessCriteriaMet" in conditions:
        return {"state": "running", "message": "Success criteria met; remaining Pods are finishing"}
    if spec.get("suspend") or "Suspended" in conditions:
        return {
            "state": "suspended",
            "message": f"Suspended: {active} active, {succeeded} succeeded; no new Pods start",
        }
    if not status.get("startTime") and not active:
        return {"state": "pending", "message": "Waiting for the Job controller to start Pods"}
    retries = f"; {failed} of {backoff} retries used" if failed else ""
    if not active and failed:
        return {"state": "running", "message": f"Waiting to retry after {failed} failure(s) (backoff){retries}"}
    return {
        "state": "running",
        "message": f"{active} active, {succeeded} of {completions} succeeded{retries}",
    }


# --------------------------------------------------------------------------- rows


def summarize(key: str, obj: Obj) -> Obj:
    spec, status = obj.get("spec") or {}, obj.get("status") or {}
    row = _base(obj)
    if key == "pods":
        return pod_view(obj) | row
    if key == "deployments":
        row.update(
            ready=f"{status.get('readyReplicas', 0)}/{spec.get('replicas', 1)}",
            replicas=spec.get("replicas", 1),
            up_to_date=status.get("updatedReplicas", 0),
            available=status.get("availableReplicas", 0),
            images=_images(spec.get("template")),
            strategy=(spec.get("strategy") or {}).get("type"),
            rollout=deployment_rollout(obj),
        )
    elif key == "replicasets":
        row.update(
            desired=spec.get("replicas", 0),
            current=status.get("replicas", 0),
            ready=status.get("readyReplicas", 0),
            owner=_owner(obj),
            revision=(_meta(obj).get("annotations") or {}).get("deployment.kubernetes.io/revision"),
            images=_images(spec.get("template")),
        )
    elif key == "statefulsets":
        row.update(
            ready=f"{status.get('readyReplicas', 0)}/{spec.get('replicas', 1)}",
            replicas=spec.get("replicas", 1),
            service=spec.get("serviceName"),
            images=_images(spec.get("template")),
            rollout=statefulset_rollout(obj),
        )
    elif key == "daemonsets":
        row.update(
            desired=status.get("desiredNumberScheduled", 0),
            current=status.get("currentNumberScheduled", 0),
            ready=status.get("numberReady", 0),
            up_to_date=status.get("updatedNumberScheduled", 0),
            available=status.get("numberAvailable", 0),
            node_selector=((spec.get("template") or {}).get("spec") or {}).get("nodeSelector") or {},
            images=_images(spec.get("template")),
            rollout=daemonset_rollout(obj),
        )
    elif key == "jobs":
        conditions = {c.get("type"): c.get("status") for c in status.get("conditions") or []}
        state = (
            "Complete"
            if conditions.get("Complete") == "True"
            else "Failed"
            if conditions.get("Failed") == "True"
            else "Suspended"
            if spec.get("suspend")
            else "Running"
        )
        row.update(
            completions=f"{status.get('succeeded', 0)}/{spec.get('completions', 1)}",
            status=state,
            active=status.get("active", 0),
            failed=status.get("failed", 0),
            started=status.get("startTime"),
            finished=status.get("completionTime"),
            owner=_owner(obj),
            images=_images(spec.get("template") or {}),
            outcome=job_outcome(obj),
        )
    elif key == "cronjobs":
        row.update(
            schedule=spec.get("schedule"),
            timezone=spec.get("timeZone"),
            suspend=bool(spec.get("suspend")),
            active=len(status.get("active") or []),
            last_schedule=status.get("lastScheduleTime"),
            last_success=status.get("lastSuccessfulTime"),
            concurrency=spec.get("concurrencyPolicy", "Allow"),
            images=_images(((spec.get("jobTemplate") or {}).get("spec") or {}).get("template")),
        )
    elif key == "services":
        ingress = ((status.get("loadBalancer") or {}).get("ingress")) or []
        row.update(
            type=spec.get("type", "ClusterIP"),
            cluster_ip=spec.get("clusterIP"),
            external_name=spec.get("externalName"),
            external=[i.get("ip") or i.get("hostname") for i in ingress] + list(spec.get("externalIPs") or []),
            ports=[
                f"{p.get('port')}{':' + str(p['nodePort']) if p.get('nodePort') else ''}/{p.get('protocol', 'TCP')}"
                for p in spec.get("ports") or []
            ],
            selector=spec.get("selector") or {},
        )
    elif key == "ingresses":
        rules = spec.get("rules") or []
        addresses = (status.get("loadBalancer") or {}).get("ingress") or []
        row.update(
            ingress_class=spec.get("ingressClassName"),
            hosts=[rule.get("host") or "*" for rule in rules],
            paths=sum(len((rule.get("http") or {}).get("paths") or []) for rule in rules),
            addresses=[item.get("ip") or item.get("hostname") for item in addresses],
            tls_hosts=[host for tls in spec.get("tls") or [] for host in tls.get("hosts") or []],
        )
    elif key == "networkpolicies":
        policy_types = spec.get("policyTypes") or ["Ingress"]
        row.update(
            pod_selector=(spec.get("podSelector") or {}).get("matchLabels") or {},
            policy_types=policy_types,
            ingress_rules=len(spec.get("ingress") or []),
            egress_rules=len(spec.get("egress") or []),
        )
    elif key == "endpointslices":
        endpoints = obj.get("endpoints") or []
        row.update(
            service=(row["labels"] or {}).get("kubernetes.io/service-name"),
            address_type=obj.get("addressType"),
            endpoints=len(endpoints),
            ready_endpoints=sum(
                1 for endpoint in endpoints if (endpoint.get("conditions") or {}).get("ready") is not False
            ),
            addresses=[address for endpoint in endpoints for address in endpoint.get("addresses") or []],
            ready_addresses=[
                address
                for endpoint in endpoints
                if (endpoint.get("conditions") or {}).get("ready") is not False
                for address in endpoint.get("addresses") or []
            ],
            ports=[
                f"{p.get('name') + ':' if p.get('name') else ''}{p.get('port')}/{p.get('protocol', 'TCP')}"
                for p in obj.get("ports") or []
            ],
        )
    elif key == "persistentvolumes":
        claim = spec.get("claimRef") or {}
        row.update(
            phase=status.get("phase", "Available"),
            capacity=(spec.get("capacity") or {}).get("storage"),
            access_modes=spec.get("accessModes") or [],
            reclaim_policy=spec.get("persistentVolumeReclaimPolicy", "Retain"),
            storage_class=spec.get("storageClassName"),
            claim=f"{claim.get('namespace')}/{claim.get('name')}" if claim.get("name") else None,
        )
    elif key == "persistentvolumeclaims":
        row.update(
            phase=status.get("phase", "Pending"),
            requested=((spec.get("resources") or {}).get("requests") or {}).get("storage"),
            capacity=((status.get("capacity") or {}).get("storage")),
            access_modes=status.get("accessModes") or spec.get("accessModes") or [],
            storage_class=spec.get("storageClassName"),
            volume=spec.get("volumeName"),
        )
    elif key == "storageclasses":
        row.update(
            provisioner=obj.get("provisioner"),
            reclaim_policy=obj.get("reclaimPolicy", "Delete"),
            binding_mode=obj.get("volumeBindingMode", "Immediate"),
            allow_expansion=bool(obj.get("allowVolumeExpansion", False)),
            default=(
                (_meta(obj).get("annotations") or {}).get("storageclass.kubernetes.io/is-default-class") == "true"
                or (_meta(obj).get("annotations") or {}).get("storageclass.beta.kubernetes.io/is-default-class")
                == "true"
            ),
        )
    elif key == "csidrivers":
        row.update(
            attach_required=spec.get("attachRequired"),
            pod_info_on_mount=spec.get("podInfoOnMount"),
            fs_group_policy=spec.get("fsGroupPolicy"),
            volume_lifecycle_modes=spec.get("volumeLifecycleModes") or [],
            storage_capacity_tracking=bool(spec.get("storageCapacity", False)),
        )
    elif key == "volumeattachments":
        source = spec.get("source") or {}
        row.update(
            driver=spec.get("attacher"),
            node=spec.get("nodeName"),
            persistent_volume=source.get("persistentVolumeName"),
            attached=bool(status.get("attached", False)),
            attach_error=(status.get("attachError") or {}).get("message"),
            detach_error=(status.get("detachError") or {}).get("message"),
        )
    elif key == "gatewayclasses":
        conditions = {item.get("type"): item for item in status.get("conditions") or []}
        row.update(
            controller=spec.get("controllerName"),
            accepted=(conditions.get("Accepted") or {}).get("status"),
            reason=(conditions.get("Accepted") or {}).get("reason"),
        )
    elif key == "gateways":
        conditions = {item.get("type"): item for item in status.get("conditions") or []}
        row.update(
            gateway_class=(spec.get("gatewayClassName")),
            listeners=len(spec.get("listeners") or []),
            addresses=[item.get("value") for item in status.get("addresses") or []],
            programmed=(conditions.get("Programmed") or {}).get("status"),
            accepted=(conditions.get("Accepted") or {}).get("status"),
        )
    elif key == "httproutes":
        parent_conditions = [
            condition for parent in status.get("parents") or [] for condition in parent.get("conditions") or []
        ]
        conditions = {item.get("type"): item for item in parent_conditions}
        row.update(
            hosts=spec.get("hostnames") or ["*"],
            parents=[
                f"{parent.get('namespace') + '/' if parent.get('namespace') else ''}{parent.get('name')}"
                for parent in spec.get("parentRefs") or []
            ],
            rules=len(spec.get("rules") or []),
            accepted=(conditions.get("Accepted") or {}).get("status"),
            resolved_refs=(conditions.get("ResolvedRefs") or {}).get("status"),
        )
    elif key == "referencegrants":
        row.update(from_count=len(spec.get("from") or []), to_count=len(spec.get("to") or []))
    elif key == "resourcequotas":
        hard = status.get("hard") or spec.get("hard") or {}
        used = status.get("used") or {}
        row.update(
            hard=[f"{key}: {value}" for key, value in sorted(hard.items())],
            used=[f"{key}: {value}" for key, value in sorted(used.items())],
            resource_count=len(hard),
        )
    elif key == "limitranges":
        limits = spec.get("limits") or []
        row.update(
            limit_types=[item.get("type") for item in limits],
            limit_count=len(limits),
        )
    elif key in ("roles", "clusterroles"):
        row.update(rule_count=len(obj.get("rules") or []), aggregated=bool(obj.get("aggregationRule")))
    elif key in ("rolebindings", "clusterrolebindings"):
        role_ref = obj.get("roleRef") or {}
        row.update(
            role_kind=role_ref.get("kind"),
            role_name=role_ref.get("name"),
            subject_count=len(obj.get("subjects") or []),
        )
    elif key == "validatingadmissionpolicies":
        row.update(
            failure_policy=spec.get("failurePolicy") or "Fail",
            validation_count=len(spec.get("validations") or []),
            warning_count=len((status.get("typeChecking") or {}).get("expressionWarnings") or []),
        )
    elif key == "validatingadmissionpolicybindings":
        row.update(
            policy_name=spec.get("policyName"),
            validation_actions=spec.get("validationActions") or [],
        )
    elif key == "serviceaccounts":
        row.update(
            automount_token=obj.get("automountServiceAccountToken"),
            image_pull_secrets=[ref["name"] for ref in obj.get("imagePullSecrets") or [] if ref.get("name")],
        )
    elif key == "configmaps":
        keys = sorted([*(obj.get("data") or {}), *(obj.get("binaryData") or {})])
        row.update(keys=keys)
    elif key == "secrets":
        row.update(type=obj.get("type"), keys=sorted(obj.get("data") or {}))
    return row


# --------------------------------------------------------------------------- YAML-ready objects


def clean_for_edit(obj: Obj) -> Obj:
    """Strip server-managed fields so the object can be edited and re-applied."""
    result = copy.deepcopy(obj)
    result.pop("status", None)
    meta = result.get("metadata") or {}
    for field in ("managedFields", "uid", "resourceVersion", "generation", "creationTimestamp", "selfLink"):
        meta.pop(field, None)
    annotations = meta.get("annotations") or {}
    annotations.pop(LAST_APPLIED, None)
    annotations.pop("deployment.kubernetes.io/revision", None)
    if not annotations:
        meta.pop("annotations", None)
    return result


def clean_for_view(obj: Obj) -> Obj:
    result = copy.deepcopy(obj)
    meta = result.get("metadata") or {}
    meta.pop("managedFields", None)
    (meta.get("annotations") or {}).pop(LAST_APPLIED, None)
    return result


def redact_secret(obj: Obj) -> Obj:
    """Replace Secret values with a placeholder (values are revealed only on explicit, audited request)."""
    if obj.get("kind") != "Secret":
        return obj
    result = copy.deepcopy(obj)
    for field in ("data", "stringData"):
        if isinstance(result.get(field), dict):
            result[field] = {k: REDACTED for k in result[field]}
    return result


def container_states(pod: Obj) -> list[Obj]:
    """Per-container log/exec facts from the Pod's own status (regular, init and ephemeral).

    ``previous_logs`` is true only when Kubernetes recorded a terminated earlier instance,
    which is when a previous-container log can exist; ``started`` is false while a
    container has never run, so it has no current log yet.
    """
    spec, status = pod.get("spec") or {}, pod.get("status") or {}
    statuses = {
        s.get("name"): s
        for group in ("initContainerStatuses", "containerStatuses", "ephemeralContainerStatuses")
        for s in status.get(group) or []
        if isinstance(s, dict)
    }
    rows: list[Obj] = []
    for kind, group in (("init", "initContainers"), ("regular", "containers"), ("ephemeral", "ephemeralContainers")):
        for container in spec.get(group) or []:
            name = container.get("name")
            if not name:
                continue
            observed = statuses.get(name) or {}
            state = observed.get("state") or {}
            current = next(iter(state), None)
            rows.append(
                {
                    "name": name,
                    "type": kind,
                    "state": current or "unknown",
                    "reason": (state.get(current) or {}).get("reason") if current else None,
                    "started": current in {"running", "terminated"} or bool(observed.get("lastState")),
                    "previous_logs": bool((observed.get("lastState") or {}).get("terminated")),
                    "restarts": observed.get("restartCount", 0),
                }
            )
    return rows
