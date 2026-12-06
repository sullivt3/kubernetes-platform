"""Offline recovery without a working platform database.

python -m app.modules.observability.cli --help
"""

import argparse
import json
import tempfile
import time
import uuid
from pathlib import Path

from app.modules.observability import engine, planning


def main():
    parser = argparse.ArgumentParser(description="Recover a trusted age-encrypted observability archive")
    parser.add_argument("action", choices=["inspect", "restore", "verify", "resume-source"])
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--identity", type=Path)
    parser.add_argument("--kubeconfig", type=Path)
    parser.add_argument("--namespace")
    parser.add_argument("--node")
    parser.add_argument("--storage-class")
    parser.add_argument("--confirm")
    parser.add_argument("--pause-state", type=Path)
    parser.add_argument("--rto-minutes", type=int, default=30, choices=range(1, 1441), metavar="MINUTES")
    for name in (
        "cpu-request-millicores",
        "cpu-limit-millicores",
        "memory-request-mib",
        "memory-limit-mib",
        "readiness-timeout-seconds",
    ):
        parser.add_argument("--grafana-" + name, type=int)
    args = parser.parse_args()
    values = {
        key.removeprefix("grafana_"): value
        for key, value in vars(args).items()
        if key.startswith("grafana_") and value is not None
    }
    if values and args.action != "restore":
        parser.error("Grafana overrides are only valid for a new restore")
    try:
        settings = planning.GrafanaSettings.model_validate(values) if values else None
    except ValueError:
        parser.error("Invalid Grafana sizing: requests must fit limits; check supported bounds")
    if args.action == "resume-source":
        if not args.pause_state or not args.kubeconfig:
            parser.error("resume-source requires --pause-state and --kubeconfig")
        state = json.loads(args.pause_state.read_text())
        if args.confirm != state["plan"]["namespace"]:
            parser.error("--confirm must repeat the source namespace")
        k = engine.Kube(args.kubeconfig)
        engine.cleanup_helpers(k, state["plan"]["namespace"], state["token"])
        engine.resume(k, state["plan"], state["token"])
        print("Owned pause resumed; original data was retained.")
        return
    if not args.archive or not args.identity:
        parser.error("--archive and --identity are required")
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="kp-offline-recovery-") as folder:
        bundle = engine.unpack(args.archive, args.identity, Path(folder))
        if args.action == "inspect":
            print(
                json.dumps(
                    {
                        "id": bundle["backup_id"],
                        "data_at": bundle["data_at"],
                        "namespace": bundle["namespace"],
                        "components": {
                            c: {k: v for k, v in p.items() if k != "archive_sha256"}
                            for c, p in bundle["transfers"].items()
                        },
                    },
                    indent=2,
                )
            )
            return
        if (
            not all([args.kubeconfig, args.namespace, args.node])
            or (args.action == "restore" and not args.storage_class)
            or args.confirm != args.namespace
        ):
            parser.error("restore requires --kubeconfig, --namespace, --node, --storage-class and matching --confirm")
        if args.action == "verify":
            k = engine.Kube(args.kubeconfig)
            owner = k.get("namespace", args.namespace)["metadata"].get("labels", {}).get(engine.MARKER)
            if not owner:
                parser.error("Namespace is not an owned retained restore")
            accepted = engine.retained_identity(k, bundle, args.namespace, args.node, owner)
            result = engine.verify_retained(
                k, bundle, Path(folder), args.namespace, args.node, owner, accepted, str(uuid.uuid4()), time.time()
            )
            result.update(
                rto_seconds=None, rto_target_met=None, note="Offline verification has no original operation timer"
            )
            print(json.dumps(result, indent=2))
            return
        effective = planning.apply(bundle, settings)
        k = engine.Kube(args.kubeconfig)
        k.deadline = started + min(1800, args.rto_minutes * 60)
        admission = planning.capacity(k, effective, args.node)
        result = engine.restore(
            k,
            effective,
            Path(folder),
            args.namespace,
            args.node,
            args.storage_class,
            str(uuid.uuid4()),
            timeout_seconds=min(1800, args.rto_minutes * 60),
        )
        engine.check_budget(k)
        result.update(
            capacity=admission,
            grafana_settings=planning.describe(effective),
            restore_seconds=round(time.monotonic() - started, 3),
            rto_target_met=time.monotonic() - started <= args.rto_minutes * 60,
        )
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
