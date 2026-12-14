# Phases 1–8 loose ends

Recorded December 7, 2026. The selected Phase 8 features and local recovery drills
are complete within their supported scope. That does not mean every requirement
from the original roadmap has been implemented or qualified for production.
This document records the remaining work; it does not authorize implementation.

| Area | What remains |
|---|---|
| **Phase 1: complete within scope** | No functional closure items remain. All ten steps are complete; [final evidence, usage and limits](phase-1-closure.md) distinguish the supported lab qualification from open production/HA/provider/storage release gates. |
| **Phase 2: workload UI** | Pods, Deployments, standalone ReplicaSets, StatefulSets, DaemonSets, Jobs and CronJobs share a guided create/edit form (Steps 4–6), Services have a form on the same Service builder (Step 7), and ConfigMaps and Secrets have forms with explicit per-key keep/replace/delete (Step 8). The generic explorer backend (Step 9) and its UI with schema-driven editing (Step 10) are complete. The [14-step completion plan](phase-2-completion-plan.md) records the scope; Step 1 established the [acceptance contract](phase-2-acceptance-checklist.md), with 56 criteria. Step 2 completed [core workspace consistency](phase-2-workspaces.md) and verified four criteria; Step 3 completed [review/mutation safeguards](phase-2-mutations.md); Step 4 completed shared container forms; Step 5 added StatefulSet/DaemonSet forms and lifecycle clarity (its real-PVC criterion P2-04d was verified in Step 13); Step 6 added Job/CronJob forms, run feedback and observed outcomes; Step 7 added the Service form and observed endpoints/addresses (live connectivity P2-06d was verified in Step 13); Step 8 added ConfigMap/Secret forms that never load Secret values (live consumer evidence P2-07d was verified in Step 13); Step 9 added the bounded, policy-checked explorer backend; Step 10 added **Kubernetes → API explorer** with retained URL identity, an audited form schema and generated forms with a reviewed YAML fallback (verified by a Level 1 live run on December 14); Step 11 made workload actions report accepted versus observed generations with visible autoscaler conflicts, gave logs explicit container states and bounded, closable follow sessions, tied events to the current object and hardened pod terminals, and made apply rejections name the field and reason without submitted values (verified by a Level 1 live run on December 14); Step 12 mapped all 56 criteria to named tests in the [automated acceptance map](phase-2-automated-acceptance.md), added real-principal authorization tests for every workload and explorer route, and combined the fixture browser runners; Step 13 ran the isolated live workload validation across all ten kinds, using a disposable hostPath PersistentVolume for StatefulSet persistence (not CSI or dynamic-provisioning evidence), and fixed two drift-check defects that blocked applying reviewed Pods and Jobs. 55 of 56 criteria are verified; P2-14d remains for Step 14, which awaits authorization. |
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
The [Phase 2 completion plan](phase-2-completion-plan.md) follows the same acceptance → implementation → automated/live validation → closure approach, in fourteen focused steps. Steps 1–3 are complete through the acceptance contract, workspace consistency and bounded mutation safeguards; Steps 4–14 remain unstarted.
The separate [production readiness review](production-readiness-review.md) tracks
dependency findings and release gates `PR-01`–`PR-10`; phase completion does not
remove those gates. [Phase 8 remaining work](phase-8-remaining.md) retains the
implemented extensions, evidence, qualification boundaries and explicit deferrals.

Independent repository replication remains deferred until suitable independent
storage is available. Keep the validated monitoring backup schedule paused.
