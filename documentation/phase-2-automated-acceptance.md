# Phase 2 automated acceptance coverage

Step 12 maps every Phase 2 acceptance criterion to named automated tests and records
the gaps that automation cannot close. Criterion text and supported scope stay in the
[acceptance checklist](phase-2-acceptance-checklist.md). Earlier steps' evidence remains
in that checklist's step sections; this file names where each criterion is exercised.

`backend/tests/test_phase2_acceptance.py::test_acceptance_map_names_existing_tests` reads
the table below. It fails when a criterion ID is missing or repeated, or when a named
backend test, frontend test title or browser check no longer exists. A renamed or deleted
test therefore cannot leave a criterion silently unmapped.

How to read the references:
- **Backend:** `file.py::Class::test` under `backend/tests/`. They run against the isolated
  PostgreSQL/Redis test services. Kubernetes and the identity provider's HTTP are
  fixtures; authentication, memberships, scope and API policies are real.
- **Frontend:** `file.test.ts › "title"` under `frontend/tests/` (Vitest).
- **Browser:** `check-phase2-*.py::function` under `scripts/`. These run against a built
  UI with **every API request and terminal socket intercepted**. They establish UI
  behavior with fixture data, not backend authorization or live workload behavior.
- **Boundary:** what the references do not establish, and where that evidence lives.

## Real authorization across every Phase 2 route

`test_phase2_acceptance.py` adds the cross-cutting authorization evidence that 14a
requires (actual principals, not hidden buttons):

- `test_route_table_equals_the_served_phase2_routes`: the test's table of 24 HTTP routes
  must equal the served workload and explorer routes plus the shared Pod, event and
  namespace reads. The pod terminal must be the only Phase 2 WebSocket. Adding a route
  without adding it to these checks fails the suite.
- `test_other_projects_and_organizations_withhold_every_route_before_transport`: three
  registrations in two projects of one organization and in a second organization (two of
  them with the same name). From each scope, every route and the terminal for each other
  scope's cluster returns 404 (or a `not_found` stream event, or close code 4404), and no
  request reaches the Kubernetes transport.
- `test_roles_reach_reads_and_only_writers_reach_writes_reveal_and_exec`: as
  viewer, operator and platform-admin, every route is called with a valid body. Viewers
  get 403 on every write, reveal, schema and review route, and 4403 on the terminal,
  with no Kubernetes request. Writers are never refused by authentication, permission or
  validation (no 401, 403 or 422). The schema route requires `secrets.reveal` because
  schema examples and defaults can carry values.

## Criterion map

| ID | Backend | Frontend | Browser | Boundary |
|---|---|---|---|---|
| 01a | `test_workloads.py::TestWorkloadApi::test_core_workspace_identity_and_namespace`, `test_workloads.py::TestWorkloadApi::test_list_get_and_history`, `test_workloads.py::TestSummaries::test_rows` | `workspace-state.test.ts › "does not impose namespace filters on cluster-scoped objects"` | `check-phase2-workspaces.py::run` | Fixture lists; live reads in Step 13 |
| 01b | `test_workloads.py::TestWorkloadApi::test_workspace_related_reads_are_independent_and_partial` | `workspace-state.test.ts › "retains selected namespace missing from inventory and rejects unsupported tab names"` | `check-phase2-workspaces.py::run` | — |
| 01c | `test_workloads.py::TestWorkloadApi::test_workspace_owned_pods_ignore_matching_labels_without_owner` | `workspace-state.test.ts › "round-trips list filters separately from pinned details and tabs"`, `workspace-state.test.ts › "cannot inherit filters or controls from another cluster"`, `workspace-state.test.ts › "links supported owner kinds and related objects to their pinned workspace"` | `check-phase2-workspaces.py::run` | — |
| 01d | `test_phase2_acceptance.py::test_roles_reach_reads_and_only_writers_reach_writes_reveal_and_exec`, `test_inventory_consistency.py::test_pod_detail_identity_events_and_reserved_boundary` | `workload-reviews.test.ts › "does not invent action preconditions without a verified UID and resourceVersion"` | `check-phase2-workspaces.py::run` | Keyboard and 390 px viewport checked in the browser runner only |
| 02a | `test_workload_reviews.py::test_manifest_limits_and_policy_are_fail_closed`, `test_workload_reviews.py::test_byte_limit_and_duplicate_objects_are_rejected`, `test_workload_reviews.py::test_immutable_errors_report_safe_field_paths_not_rejected_values`, `test_workloads.py::TestWorkloadApi::test_apply_dry_run_then_apply` | `workload-reviews.test.ts › "invalidates changes to text, namespace, cluster, force or the live identity/version"` | `check-phase2-mutations.py::run` | — |
| 02b | `test_workload_reviews.py::test_apply_review_is_bound_and_expires`, `test_workload_reviews.py::test_review_isolated_by_real_actor_context_and_permissions`, `test_workload_reviews.py::test_concurrent_execution_can_claim_review_only_once`, `test_workload_reviews.py::test_live_identity_or_version_change_invalidates_review`, `test_phase2_acceptance.py::test_other_projects_and_organizations_withhold_every_route_before_transport`, `test_workload_reviews.py::test_reviewed_pod_with_admission_generated_token_volume_can_be_applied`, `test_workload_reviews.py::test_drift_comparison_ignores_only_the_generated_token_volume_name`, `test_workload_reviews.py::test_reviewed_job_whose_dry_run_generates_its_uid_can_be_applied`, `test_workload_reviews.py::test_drift_comparison_ignores_only_the_objects_own_generated_uid` | `workload-reviews.test.ts › "requires a real successful unexpired review, including its server ID"` | `check-phase2-mutations.py::run` | — |
| 02c | `test_workload_reviews.py::test_force_requires_separate_consent_and_is_audited`, `test_workload_reviews.py::test_editor_snapshot_and_unknown_fields_ownership_and_status_are_preserved`, `test_workload_reviews.py::test_direct_actions_require_expected_identity_and_delete_has_write_preconditions`, `test_workload_reviews.py::test_create_race_never_adopts_another_object`, `test_workload_reviews.py::test_update_race_is_rejected_by_api_server_precondition` | `workloads.test.ts › "changes only declared fields and keeps unknown/advanced content"` | `check-phase2-mutations.py::run` | — |
| 02d | `test_workload_reviews.py::test_partial_failure_and_unknown_outcome_are_honest_and_non_replayable`, `test_workload_reviews.py::test_sensitive_payload_is_encrypted_and_errors_withhold_values`, `test_workloads.py::TestPlan::test_create_update_unchanged_and_errors` | `workload-reviews.test.ts › "withholds raw Secret export, including nested Lists and invalid YAML"` | `check-phase2-mutations.py::run` | — |
| 03a | `test_workload_reviews.py::test_guided_form_kinds_create_through_the_shared_review` | `workloads.test.ts › "builds a two-container Deployment with every common field and a Service"`, `workloads.test.ts › "builds a standalone Pod with a kind-correct restart policy and no controller fields"`, `workloads.test.ts › "builds a standalone ReplicaSet without a Service or strategy"` | `check-phase2-mutations.py::run_forms` | — |
| 03b | `test_workloads.py::TestWorkloadApi::test_deployment_scaling_policy` | `workloads.test.ts › "validates kind policies, selectors and references"`, `workloads.test.ts › "builds a Deployment strategy only when requested and omits the Service on demand"` | `check-phase2-mutations.py::run_forms` | — |
| 03c | `test_workload_reviews.py::test_editor_snapshot_and_unknown_fields_ownership_and_status_are_preserved` | `workloads.test.ts › "round-trips an unchanged live object exactly, listing preserved advanced fields"`, `workloads.test.ts › "reorders, removes and adds containers without losing a moved container's fields"`, `workloads.test.ts › "detects immutable selector changes on controllers instead of replacing them"`, `workloads.test.ts › "allows only API-mutable Pod changes"` | `check-phase2-mutations.py::run_forms` | — |
| 03d | `test_workload_reviews.py::test_owned_replicaset_edit_keeps_owner_and_needs_current_identity`, `test_workloads.py::TestSummaries::test_deployment_rollout_states` | `workload-operations.test.ts › "separates acceptance from what the controller observed"` | `check-phase2-mutations.py::run_forms` | — |
| 04a | `test_workload_reviews.py::test_guided_statefulset_creates_its_headless_service_first` | `workloads.test.ts › "builds a StatefulSet with its headless Service first, claim templates, partition and retention"`, `workloads.test.ts › "validates StatefulSet identity, storage and strategy rules"`, `workloads.test.ts › "round-trips a live StatefulSet and refuses immutable storage/identity edits"` | `check-phase2-mutations.py::run_step5_forms` | — |
| 04b | `test_workloads.py::TestStatefulPrerequisites::test_daemonset_detail_reports_observed_rollout` | `workloads.test.ts › "builds a DaemonSet without replicas and edits it keeping scheduling fields"`, `workloads.test.ts › "previews DaemonSet node eligibility from labels and taints"` | `check-phase2-mutations.py::run_step5_forms` | — |
| 04c | `test_workloads.py::TestSummaries::test_statefulset_and_daemonset_rollout_states`, `test_workloads.py::TestStatefulPrerequisites::test_statefulset_detail_reports_identity_storage_and_retention`, `test_workloads.py::TestStatefulPrerequisites::test_statefulset_prerequisite_reads_are_independent` | — | `check-phase2-mutations.py::run_step5_forms` | — |
| 04d | `test_workloads.py::TestStatefulPrerequisites::test_statefulset_detail_reports_identity_storage_and_retention` | — | `check-phase2-mutations.py::run_step5_forms` | **Verified live in Step 13** on a claim bound to a disposable hostPath PV (not CSI or dynamic provisioning). Fixtures cover the retention wording and claim matching |
| 05a | `test_workload_reviews.py::test_guided_form_kinds_create_through_the_shared_review` | `workloads.test.ts › "builds a Job with run settings and no controller selector, replicas or spread"`, `workloads.test.ts › "builds a CronJob with schedule, time zone, concurrency, history and a Job template"`, `workloads.test.ts › "validates schedules, unsupported time zones and batch policies clearly"` | `check-phase2-mutations.py::run_step6_forms` | Unsupported timeZone uses fixture evidence (lab scope) |
| 05b | `test_workloads.py::TestWorkloadApi::test_cronjob_trigger_and_suspend`, `test_workload_operations.py::TestControllerActions::test_run_now_retry_returns_the_same_job` | `workload-operations.test.ts › "are 12 lowercase letters or digits, as the server requires"` | `check-phase2-mutations.py::run_step6_forms`, `check-phase2-operations.py::check_actions` | — |
| 05c | `test_workloads.py::TestSummaries::test_job_outcome_states` | — | `check-phase2-mutations.py::run_step6_forms` | — |
| 05d | `test_workloads.py::TestWorkloadApi::test_scale_restart_delete` | `workloads.test.ts › "round-trips a live Job and refuses template/completion changes but allows run limits"`, `workloads.test.ts › "round-trips a live CronJob and lets template edits apply to future runs"` | `check-phase2-mutations.py::run_step6_forms` | — |
| 06a | `test_workload_reviews.py::test_guided_service_creates_and_edits_through_the_shared_review` | `workloads.test.ts › "shares one builder with Deployment and StatefulSet companion Services"`, `workloads.test.ts › "builds each supported type with named/numeric targets and protocols"` | `check-phase2-mutations.py::run_step7_forms` | — |
| 06b | `test_workload_reviews.py::test_guided_service_creates_and_edits_through_the_shared_review` | `workloads.test.ts › "round-trips a live Service exactly and keeps allocated fields on edit"`, `workloads.test.ts › "refuses cluster IP and load balancer class changes instead of recreating"`, `workloads.test.ts › "validates names, selectors, ports and type-specific fields"` | `check-phase2-mutations.py::run_step7_forms` | — |
| 06c | `test_workloads.py::TestSummaries::test_service_exposure_states`, `test_workloads.py::TestStatefulPrerequisites::test_service_detail_reports_selection_endpoints_and_attachment` | `workloads.test.ts › "reads node ports in use and workload prefill links"` | `check-phase2-mutations.py::run_step7_forms` | Missing LoadBalancer infrastructure uses fixture evidence |
| 06d | `test_workloads.py::TestStatefulPrerequisites::test_service_detail_reports_selection_endpoints_and_attachment` | — | `check-phase2-mutations.py::run_step7_forms` | **Verified live in Step 13:** selected-Pod connectivity, no-endpoint and ExternalName. Fixtures cover no-endpoint, unready, undeclared-port and ExternalName states |
| 07a | `test_workload_reviews.py::test_configmap_binary_and_immutable_data_go_through_the_shared_review` | `workloads.test.ts › "validates ConfigMap keys, sizes, encodings and immutability"`, `workloads.test.ts › "validates TLS Secrets and builds registry credentials"` | `check-phase2-mutations.py::run_step8_forms` | TLS input is structural; trust and expiry are not certified |
| 07b | `test_workload_reviews.py::test_secret_form_keeps_replaces_and_deletes_keys_with_a_guarded_replace`, `test_workload_reviews.py::test_secret_form_refuses_undecided_overlapping_and_vanished_keys`, `test_workload_reviews.py::test_secret_key_deletion_that_kubernetes_would_keep_is_refused`, `test_workload_reviews.py::test_guarded_replace_refuses_a_target_changed_after_review` | `workloads.test.ts › "edits Secrets with explicit keep, replace and delete choices and never submits markers"` | `check-phase2-mutations.py::run_step8_forms` | — |
| 07c | `test_workloads.py::TestWorkloadApi::test_secrets_redacted_and_reveal_audited`, `test_identity.py::test_viewer_cannot_write_administer_or_reveal`, `test_phase2_acceptance.py::test_roles_reach_reads_and_only_writers_reach_writes_reveal_and_exec` | `workloads.test.ts › "creates Secrets as base64 data with a preview that hides every value"` | `check-phase2-mutations.py::run_step8_forms` | Browser storage checks are fixture-only |
| 07d | `test_workload_reviews.py::test_configmap_form_edit_uses_a_guarded_replace` | `workloads.test.ts › "builds ConfigMaps with text and binary data, and edits them losslessly"` | `check-phase2-mutations.py::run_step8_forms` | **Verified live in Step 13:** a disposable consumer observed ConfigMap and Secret form edits |
| 08a | `test_explorer.py::test_catalog_discovers_beyond_registry_with_policy_and_partial_sources`, `test_explorer.py::test_unreadable_crd_definitions_leave_custom_types_unverified` | — | `check-phase2-explorer.py::run` | — |
| 08b | `test_explorer.py::test_paths_are_validated_against_discovery_with_no_subresource_proxy`, `test_explorer.py::test_custom_resource_create_patch_update_delete_through_reviews`, `test_explorer.py::test_merge_patch_refuses_status_server_metadata_and_ownership_markers` | — | `check-phase2-explorer.py::run` | — |
| 08c | `test_explorer.py::test_viewer_operator_and_project_scope`, `test_explorer.py::test_inspect_only_secret_definition_and_reserved_targets_are_refused`, `test_explorer.py::test_detail_withholds_unclassified_content_and_reveal_is_audited`, `test_phase2_acceptance.py::test_other_projects_and_organizations_withhold_every_route_before_transport` | — | `check-phase2-explorer.py::run` | — |
| 08d | `test_explorer.py::test_catalog_cache_age_refresh_and_stale_fallback`, `test_explorer.py::test_catalog_enforces_request_byte_deadline_and_descriptor_ceilings`, `test_explorer.py::test_listing_pages_bind_continuations_and_stop_at_the_logical_ceiling`, `test_explorer.py::test_discovery_concurrency_and_object_size_and_nesting_limits` | — | — | Limits tested with fakes and clocks |
| 09a | `test_explorer.py::test_denied_oversized_and_unreachable_reads_are_explicit` | `explorer.test.ts › "round-trips type, namespace, filter and a UID-pinned object with its tab"`, `explorer.test.ts › "cannot carry a selection or object across clusters"`, `explorer.test.ts › "never substitutes another version for a missing selection"`, `explorer.test.ts › "labels a selection missing from a partial catalog with the failing source"` | `check-phase2-explorer.py::run` | — |
| 09b | `test_explorer.py::test_form_schema_inlines_references_marks_unsupported_and_withholds_values`, `test_explorer.py::test_form_schema_bounds_nodes_and_depth` | `explorer.test.ts › "maps every declared construct to a control, and marks the rest unsupported"`, `explorer.test.ts › "edits nested arrays and maps immutably"`, `explorer.test.ts › "parses typed input without silent coercion"`, `explorer.test.ts › "validates required, nullable, enum, bounds, pattern, list and map constraints"` | `check-phase2-explorer.py::run` | — |
| 09c | `test_explorer.py::test_schema_endpoint_sources_states_and_audit` | `explorer.test.ts › "keeps undescribed fields and reports unsupported values instead of dropping them"`, `explorer.test.ts › "round-trips YAML 1.1 ambiguous strings and preserves unknown fields"`, `explorer.test.ts › "refuses conversions that could change meaning"` | `check-phase2-explorer.py::run` | — |
| 09d | `test_explorer.py::test_custom_resource_create_patch_update_delete_through_reviews`, `test_explorer.py::test_reviews_expire_bind_definition_and_refuse_retries`, `test_custom_resources.py::test_edit_preserves_owner_references_and_finalizers` | — | `check-phase2-explorer.py::run` | Verified live in Step 10 (Level 1, inert NetworkSets) |
| 10a | `test_workload_operations.py::TestControllerActions::test_results_report_generation_and_stale_retries_do_no_duplicate_work`, `test_workloads.py::TestWorkloadApi::test_list_get_and_history` | `workload-operations.test.ts › "separates acceptance from what the controller observed"` | `check-phase2-operations.py::check_actions` | Verified live in Step 11 (Level 1) |
| 10b | `test_workload_operations.py::TestControllerActions::test_autoscaler_conflicts_are_visible_and_refuse_direct_scaling`, `test_workload_operations.py::TestControllerActions::test_unreadable_autoscalers_refuse_scaling_without_writing`, `test_workload_reviews.py::test_policy_update_preserves_fields_and_cannot_delete_foreign_policy` | — | `check-phase2-operations.py::check_actions` | — |
| 10c | `test_workload_operations.py::test_viewer_actions_are_denied_by_the_server`, `test_phase2_acceptance.py::test_roles_reach_reads_and_only_writers_reach_writes_reveal_and_exec` | — | `check-phase2-operations.py::check_actions` | — |
| 10d | `test_workload_operations.py::TestApplyRejection::test_rejection_after_a_passing_dry_run_names_field_and_reason`, `test_workload_operations.py::TestRejections::test_node_port_range_is_explained_without_the_submitted_value`, `test_workload_operations.py::TestRejections::test_echoed_secret_values_never_pass_through`, `test_workload_operations.py::TestControllerActions::test_results_report_generation_and_stale_retries_do_no_duplicate_work` | `workload-operations.test.ts › "names only fields the message does not already name"`, `workload-operations.test.ts › "lists value-free causes only"` | `check-phase2-operations.py::check_actions` | Node-port rejection verified live in Step 11 |
| 11a | `test_workload_operations.py::TestLogs::test_container_choices_previous_and_not_started_states`, `test_workload_operations.py::TestLogs::test_runtime_removed_logs_are_states_not_log_text`, `test_workload_operations.py::test_container_states_cover_regular_init_and_ephemeral` | `workload-operations.test.ts › "keeps the server's log state distinct from denial and outages"`, `workload-operations.test.ts › "labels init, ephemeral and non-running containers"` | `check-phase2-operations.py::check_logs` | — |
| 11b | `test_workload_operations.py::TestLogs::test_follow_honors_tail_and_timestamps_and_reports_its_container`, `test_workload_operations.py::TestLogs::test_empty_log_is_not_an_error` | `workload-operations.test.ts › "explains why a follow session ended"` | `check-phase2-operations.py::check_logs` | — |
| 11c | `test_workload_operations.py::TestLogs::test_follow_bounds_lines_bytes_sessions_and_access`, `test_workload_operations.py::test_log_stream_close_unblocks_and_releases` | `workload-operations.test.ts › "drops the oldest lines past the line limit"`, `workload-operations.test.ts › "drops the oldest lines past the character limit"` | `check-phase2-operations.py::check_logs` | — |
| 11d | `test_workload_operations.py::TestLogs::test_replaced_denied_unavailable_and_truncated_logs`, `test_workload_operations.py::TestLogs::test_follow_refusals_arrive_as_events`, `test_workload_operations.py::test_logs_and_terminal_respect_reserved_runtimes_and_project_scope` | — | `check-phase2-operations.py::check_logs` | Log contents are never certified secret-free |
| 12a | `test_inventory_consistency.py::test_pod_detail_identity_events_and_reserved_boundary` | — | `check-phase2-operations.py::check_events` | Same-name recreation verified live in Step 11 |
| 12b | `test_workload_operations.py::test_event_views_do_not_invent_counts_or_sources` | — | `check-phase2-operations.py::check_events` | — |
| 12c | `test_workload_operations.py::test_event_failures_distinguish_denied_from_failed`, `test_inventory_consistency.py::test_events_report_display_limit_and_node_event_failure` | — | `check-phase2-operations.py::check_events` | — |
| 12d | `test_phase2_acceptance.py::test_other_projects_and_organizations_withhold_every_route_before_transport` | `workspace-state.test.ts › "cannot inherit filters or controls from another cluster"` | `check-phase2-operations.py::check_events` | — |
| 13a | `test_workload_operations.py::TestTerminal::test_target_is_validated_before_a_session_opens`, `test_identity.py::test_viewer_terminal_denied_before_cluster_access`, `test_identity.py::test_unauthenticated_api_and_terminal_are_rejected`, `test_workloads.py::TestWorkloadApi::test_terminal_rejects_foreign_origin`, `test_command_sessions.py::test_ordinary_resource_routes_cannot_access_runtime_credentials_or_shell` | `workload-operations.test.ts › "distinguishes refusals, revoked access and a lost connection"` | `check-phase2-operations.py::check_terminal` | — |
| 13b | `test_workloads.py::TestTerminalFraming::test_frames`, `test_workloads.py::TestTerminalFraming::test_exec_url`, `test_workload_operations.py::test_terminal_frames_ignore_malformed_input` | — | `check-phase2-operations.py::check_terminal` | Shell I/O verified live in Step 11 |
| 13c | `test_workload_operations.py::TestTerminal::test_access_change_closes_an_open_session`, `test_workload_operations.py::test_still_allowed_requires_login_permission_and_cluster` | — | `check-phase2-operations.py::check_terminal` | — |
| 13d | `test_workload_operations.py::TestTerminal::test_session_audit_has_identity_and_outcome_only` | — | — | — |
| 14a | `test_phase2_acceptance.py::test_acceptance_map_names_existing_tests`, `test_phase2_acceptance.py::test_route_table_equals_the_served_phase2_routes` | — | — | This file |
| 14b | — | — | `check-phase2-acceptance.py::main` | Fixture data only: every request is intercepted |
| 14c | — | — | — | **Step 13 live run** (recorded in the checklist); not automatable here |
| 14d | — | — | — | **Closure (Step 14):** documentation review, recorded in [phase-2-closure.md](phase-2-closure.md) |

## Browser journeys (14b)

`scripts/check-phase2-acceptance.py` runs the four maintained Phase 2 browser runners in
order, each as platform-admin, operator and viewer, and writes a summary under the ignored
`.tools/phase2-step12/`:

| Runner | Journeys |
|---|---|
| `check-phase2-workspaces.py` | Ten kinds, pinned identity, tabs, history and reload, partial and failed reads, context reset, keyboard opening and a 390 px viewport |
| `check-phase2-mutations.py` | Review, dry run, apply and its invalidation; Step 4–8 forms; owner acknowledgement; Secret keep/replace/delete without stored values |
| `check-phase2-explorer.py` | Catalog selection, history, partial catalog, schema forms, YAML fallback, reveal and changes reviewed against discovered paths |
| `check-phase2-operations.py` | Accepted-versus-observed actions, autoscaler refusal, Run now, container logs, follow and its cleanup, events, terminal and refusals |

Viewers are checked for absent or disabled write controls, and every runner fails if a
viewer session sends a write. The runners show UI behavior only: their data and API
answers are fixtures and nothing reaches FastAPI or a cluster. Server-side denial is
established by the backend tests above.

## Running the checks

Source `scripts/dev-env.sh`. Run pytest processes **one at a time**: the fixtures rebuild
and truncate the shared `kplatform_test` database.

```bash
cd backend
pytest tests/test_phase2_acceptance.py tests/test_workload_operations.py \
  tests/test_workload_reviews.py tests/test_workloads.py tests/test_explorer.py \
  tests/test_custom_resources.py tests/test_identity.py tests/test_inventory_consistency.py \
  tests/test_command_sessions.py tests/test_phase1_acceptance.py -q
ruff check app tests && ruff format --check app tests && mypy app
cd ../frontend && npm run typecheck && npm run lint && npm test && npm run build
cd .. && PHASE2_UI_BASE=http://127.0.0.1:3000 python scripts/check-phase2-acceptance.py
```

## Gaps that stay open

- **P2-04d, P2-06d and P2-07d** were verified live in Step 13, not by these tests; their
  fixture references show the states and wording only. P2-04d used a hostPath
  PersistentVolume, so it says nothing about CSI or dynamic provisioning.
- **P2-14c** is the Step 13 live run; **P2-14d** is the Step 14 [closure record](phase-2-closure.md).
- Mobile and keyboard paths are checked by the workspace runner (narrow viewport, keyboard
  opening). Other dialogs are checked at desktop size only.
- Browser runners use fixture data and do not qualify live workloads. Live evidence
  so far comes from the Level 1 runs of Steps 7, 9, 10 and 11 and the Step 13 live validation, recorded in the checklist.
