# Phases 1–8 loose ends

Recorded December 7, 2026. The selected Phase 8 features and local recovery drills
are complete within their supported scope. That does not mean every requirement
from the original roadmap has been implemented or qualified for production.
This document records the remaining work; it does not authorize implementation.

| Area | What remains |
|---|---|
| **Phase 1: complete within scope** | No functional closure items remain. All ten steps are complete; [final evidence, usage and limits](phase-1-closure.md) distinguish the supported lab qualification from open production/HA/provider/storage release gates. |
| **Phase 2: complete within scope** | No functional closure items remain. All fourteen steps and 56 criteria are complete; the [closure record](phase-2-closure.md) gives the evidence matrix, the dedicated forms, schema-generated forms, YAML-only advanced fields and unsupported operations, and usage. The live qualification is one two-node Fedora lab; StatefulSet persistence was verified on a hostPath PersistentVolume, not CSI or dynamic provisioning. |
| **Phases 3–5: infrastructure/lifecycle** | Preview integrations need real-environment validation. HA creation, upgrades, node replacement and failure recovery need qualification on the combinations we intend to support. |
| **Phase 6: storage** | Velero needs a real workload-volume restore test against the intended storage provider. Additional CSI installers are optional extensions. |
| **Phase 7: administration** | Further audit filtering/reporting, credential-access review and deployment-specific authorization/identity testing remain. TLS, rate limits and related hardening overlap the production-readiness work. |
| **Phase 8: UI/documentation** | **Administration → Integrations** is still a planned page. Some older roadmap descriptions also need reconciliation with completed work. |

Additional workflow actions, remediation runbooks, write-capable scoped terminals
and application-specific converters are **extensions**, not requirements to finish
before hardening the supported product.

Use a phase-closure checklist to mark each requirement as implemented, tested,
unfinished or explicitly deferred. Close functional/test gaps for the first
supported deployment without expanding every optional feature while release
blockers remain unresolved.

The [Phase 1 completion plan](phase-1-completion-plan.md) breaks the first phase
into ten focused steps. All ten steps are complete within the [closure contract](phase-1-closure.md). The linked acceptance checklist distinguishes implementation, test evidence and remaining qualification.
The [Phase 2 completion plan](phase-2-completion-plan.md) follows the same acceptance → implementation → automated/live validation → closure approach, in fourteen focused steps. All fourteen steps are complete within the [closure contract](phase-2-closure.md).
The proposed [Phase 3 completion plan](phase-3-completion-plan.md) applies the same approach to SSH machines, inspection, discovery and the infrastructure providers; no step is started.
The separate [production readiness review](production-readiness-review.md) tracks
dependency findings and release gates `PR-01`–`PR-10`; phase completion does not
remove those gates. [Phase 8 remaining work](phase-8-remaining.md) retains the
implemented extensions, evidence, qualification boundaries and explicit deferrals.

Independent repository replication remains deferred until suitable independent
storage is available. Keep the validated monitoring backup schedule paused.
