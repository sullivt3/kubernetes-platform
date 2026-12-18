// TypeScript mirrors of the backend API schemas (backend/app/api/routes/*).
// Keep in sync with the OpenAPI document at /api/v1/openapi.json.

export type HealthStatus = "ok" | "degraded" | "unavailable";

export interface ComponentHealth {
  name: string;
  status: HealthStatus;
  message: string;
  latency_ms: number | null;
  details: Record<string, unknown>;
}

export interface ReadinessReport {
  status: HealthStatus;
  checked_at: string;
  components: ComponentHealth[];
}

export interface SystemInfo {
  app_name: string;
  version: string;
  environment: string;
  auth_mode: string;
  orchestration_mode: string;
  secret_backend: string;
  secret_primary_key_id: string | null;
  current_user: { subject: string; display_name: string; roles: string[] };
}

export type ImplementationStatus = "available" | "preview" | "planned";

export interface JsonSchema {
  type?: string;
  title?: string;
  description?: string;
  properties?: Record<string, JsonSchema & { default?: unknown }>;
  required?: string[];
  [key: string]: unknown;
}

export interface ProviderDescriptor {
  type: string;
  display_name: string;
  description: string;
  category: string;
  implementation_status: ImplementationStatus;
  planned_phase: number | null;
  capabilities: string[];
  planned_capabilities: string[];
  planned_capabilities_phase: number | null;
  credential_kinds: string[];
  credential_required: boolean;
  config_schema: JsonSchema;
}

export interface DistributionDescriptor {
  type: string;
  display_name: string;
  description: string;
  kind: "self_managed" | "managed" | "local";
  implementation_status: ImplementationStatus;
  planned_phase: number | null;
  capabilities: string[];
  supported_providers: string[];
  supported_runtimes: string[];
  supported_cnis: string[];
  default_cni: string;
  supports_existing_machines: boolean;
  options_schema: JsonSchema;
}

export type OperationStatus =
  | "pending"
  | "queued"
  | "running"
  | "cancelling"
  | "succeeded"
  | "failed"
  | "cancelled";

export type StepStatus = "pending" | "running" | "succeeded" | "failed" | "skipped" | "cancelled";

export interface OperationError {
  code: string;
  message: string;
  step?: string;
  retryable?: boolean;
}

export interface OperationSummary {
  id: string;
  type: string;
  title: string;
  status: OperationStatus;
  target_type: string | null;
  target_id: string | null;
  target_name: string | null;
  progress: number;
  current_step: string | null;
  attempt: number;
  recovery_count: number;
  requested_by_subject: string;
  error: OperationError | null;
  created_at: string;
  queued_at: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface OperationStep {
  key: string;
  name: string;
  position: number;
  status: StepStatus;
  attempts: number;
  started_at: string | null;
  finished_at: string | null;
  error: OperationError | null;
  output: Record<string, unknown>;
}

export interface OperationDetail extends OperationSummary {
  params: Record<string, unknown>;
  result: Record<string, unknown> | null;
  worker_id: string | null;
  heartbeat_at: string | null;
  cancel_requested_at: string | null;
  parent_operation_id: string | null;
  steps: OperationStep[];
}

export interface OperationLog {
  id: number;
  ts: string;
  level: "debug" | "info" | "warning" | "error";
  step_key: string | null;
  message: string;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export const CREDENTIAL_KINDS = [
  "ssh_private_key",
  "ssh_password",
  "kubeconfig",
  "proxmox_api_token",
  "vsphere_password",
  "aws_access_key",
  "azure_service_principal",
  "gcp_service_account",
  "generic_token",
] as const;
export type CredentialKind = (typeof CREDENTIAL_KINDS)[number];

export interface Credential {
  id: string;
  name: string;
  kind: CredentialKind;
  description: string | null;
  public_metadata: Record<string, string>;
  secret_backend: string;
  key_id: string;
  project_id: string | null;
  created_at: string;
  updated_at: string;
  rotated_at: string | null;
  last_used_at: string | null;
  usage: CredentialUsageSummary | null;
}

export interface CredentialUsageSummary {
  total: number;
  failing: number;
  needs_check: number;
}

export type CredentialUsageKind = "machine" | "provider_connection" | "cluster" | "notification_destination";
export type CredentialUsageState = "ok" | "failing" | "needs_check" | "unchecked" | "other_issue";

export interface CredentialUsage {
  kind: CredentialUsageKind;
  id: string;
  name: string;
  project_id: string | null;
  state: CredentialUsageState;
  message: string | null;
  checked_at: string | null;
  revalidatable: boolean;
  cluster_id: string | null;
  cluster_name: string | null;
}

export interface CredentialDetail extends Credential {
  used_by: string[];
  usages: CredentialUsage[];
}

export interface CredentialRevalidationResult {
  kind: CredentialUsageKind;
  id: string;
  name: string;
  status: "started" | "skipped";
  operation_id: string | null;
  reason: string | null;
}

export interface CredentialCreate {
  name: string;
  kind: CredentialKind;
  secret_value: string;
  description?: string | null;
  public_metadata?: Record<string, string>;
}

export interface AuditEvent {
  id: number;
  occurred_at: string;
  actor_id: string | null;
  actor_subject: string;
  action: string;
  resource_type: string;
  resource_id: string | null;
  resource_name: string | null;
  outcome: "success" | "failure" | "denied";
  request_id: string | null;
  client_ip: string | null;
  details: Record<string, unknown>;
}

export interface ClusterSummary {
  id: string;
  name: string;
  display_name: string | null;
  description: string | null;
  distribution: string;
  origin: string;
  lifecycle_state: string;
  kubernetes_version: string | null;
  api_endpoint: string | null;
  last_contact_at: string | null;
  created_at: string;
  node_count: number;
  active_operation_id: string | null;
  kubeconfig_context: string | null;
  api_server_override: string | null;
  tls_server_name: string | null;
  connected: boolean;
  /** Last observed health (periodic probe); see observed_at. */
  health: import("./kube").ClusterHealth | null;
  health_error: { code: string; message: string; observed_at?: string; operation_id?: string; category?: string } | null;
  observed_at: string | null;
  health_observation?: HealthObservation;
}

export interface HealthObservation {
  state: "current" | "stale" | "unknown" | "unavailable";
  source: "stored" | "live";
  observed_at: string | null;
  evaluated_at: string;
  age_seconds: number | null;
  stale_after_seconds: number;
  last_attempt_at: string | null;
}

export interface ClusterNode {
  machine_id: string;
  machine_name: string;
  node_name: string | null;
  role: "control_plane" | "worker";
  membership_state: string;
  address: string | null;
  os: string | null;
  cpu_cores: number | null;
  memory_mb: number | null;
  provisioned: boolean;
}

export interface ClusterDetail extends ClusterSummary {
  spec: ClusterSpecInput;
  status_detail: { error?: OperationError; operation_id?: string; cni?: Record<string, string> };
  has_kubeconfig: boolean;
  nodes: ClusterNode[];
  operations: OperationSummary[];
}

export interface Taint {
  key: string;
  value?: string | null;
  effect: "NoSchedule" | "PreferNoSchedule" | "NoExecute";
}

export interface MachineTemplateInput {
  cpu_cores: number;
  memory_mb: number;
  disk_gb: number;
  image?: string | null;
  provider_options?: Record<string, unknown>;
}

export interface NodePoolInput {
  name: string;
  count: number;
  existing_machine_ids: string[];
  machine_template?: MachineTemplateInput | null;
  labels?: Record<string, string>;
  taints?: Taint[];
}

export interface ClusterSpecInput {
  name: string;
  distribution: string;
  provider_type: string;
  provider_connection_id?: string | null;
  machine_credential_id?: string | null;
  kubernetes_version: string;
  container_runtime?: string;
  network: { pod_cidr: string; service_cidr: string; dns_domain: string; cni: string };
  control_plane: NodePoolInput & { endpoint?: string | null; load_balancer?: string };
  worker_pools: NodePoolInput[];
  storage?: { default_storage_class: string | null; csi_drivers: string[]; nfs_server?: string | null; nfs_share?: string | null };
  options: Record<string, unknown>;
}

export interface ClusterValidation {
  valid: boolean;
  problems: string[];
  steps: { key: string; name: string }[];
  nodes: { machine_id: string; name: string; role: string; pool: string }[];
  notes: string[];
}

export interface KubernetesVersions {
  available: boolean;
  latest: string | null;
  versions: { minor: string; latest_patch: string }[];
  minimum_minor: string;
  message: string | null;
}

export interface MachineCheck {
  key: string;
  label: string;
  status: "pass" | "warn" | "fail";
  message: string;
}

/** One difference from the previous inspection: a fact, or a check whose status changed (with its reason). */
export type InspectionChange =
  | { kind: "fact"; key: string; label: string; before: string | number | null; after: string | number | null }
  | { kind: "check"; key: string; label: string; before: MachineCheck["status"] | null; after: MachineCheck["status"]; reason: string };

/** GET /catalog/machine-inspection: the supported OS matrix and each check's meaning and rules. */
export interface MachineInspectionReference {
  supported_os: { id: string; name: string; versions: string[]; package_manager: string; notes: string }[];
  architectures: string[];
  checks: { key: string; label: string; meaning: string; passes: string; warns: string; fails: string }[];
  required_facts: string[];
}

export type MachineState =
  | "requested"
  | "provisioning"
  | "ready"
  | "unreachable"
  | "error"
  | "deprovisioning"
  | "deleted";

export interface Machine {
  id: string;
  name: string;
  lifecycle_state: MachineState;
  connectivity_status: "unknown" | "reachable" | "unreachable" | "host_key_changed" | "auth_failed";
  connectivity_stale_after_seconds?: number;
  connectivity_checked_at: string | null;
  connectivity_error: string | null;
  /** Who produced the latest SSH result: the periodic monitor, or an operation (inspection, re-trust, install). */
  connectivity_source?: "monitor" | "operation" | null;
  connectivity_operation_id?: string | null;
  last_seen_at: string | null;
  ssh_host: string | null;
  ssh_port: number;
  ssh_username: string | null;
  access_credential_id: string | null;
  host_key_fingerprint: string | null;
  host_key_type?: string | null;
  /** How the pinned key was trusted: on first use, verified against a given fingerprint, or re-trusted. */
  host_key_trust?: "first_use" | "verified" | "retrusted" | null;
  host_key_trusted_at?: string | null;
  host_key_expected_fingerprint?: string | null;
  /** The last different key a server presented instead of the pinned one. */
  host_key_presented_fingerprint?: string | null;
  host_key_presented_at?: string | null;
  addresses: { type: string; address: string }[];
  os_info: {
    pretty_name?: string;
    kernel?: string;
    hostname?: string;
    kubernetes?: { kubeadm?: string | null; containerd?: string | null; member_of_cluster?: boolean };
  };
  hardware: {
    cpu_cores?: number;
    memory_mb?: number;
    architecture?: string;
    root_disk_free_gb?: number;
    swap_mb?: number;
  };
  checks: MachineCheck[];
  labels: Record<string, string>;
  last_error: string | null;
  /** When the facts shown were gathered (the last inspection that read them). */
  inspected_at: string | null;
  /** Outcome of the latest inspection attempt; null before the first one. */
  inspection_status?: "succeeded" | "partial" | "failed" | null;
  inspection_attempted_at?: string | null;
  inspection_error?: string | null;
  inspection_changes?: InspectionChange[];
  created_at: string;
  provider_connection_id: string;
  external_id: string;
  power_state: "unknown" | "running" | "stopped" | "suspended";
  /** When the provider last reported power_state; null if it never has. */
  power_observed_at?: string | null;
  /** The last comparison with the provider; null before the first one. */
  provider_checked_at?: string | null;
  /** What that comparison found ([] when nothing needs attention); null before the first one. */
  provider_problems?: { code: string; message: string }[] | null;
  provisioned: boolean;
  requested_spec: { cpu_cores?: number; memory_mb?: number; disk_gb?: number };
  provider_metadata: Record<string, string>;
  connection_name: string | null;
  provider_type: string | null;
  cluster_id: string | null;
  cluster_name: string | null;
  cluster_role: string | null;
}

/** How a connection's TLS is verified (backend ConnectionSummary.tls_mode). */
export type TlsMode = "system_trust" | "ca_bundle" | "pinned" | "not_verified" | "local_socket" | "not_applicable";

/** Why a connection's last validation failed (backend ValidationFailure). */
export type ValidationFailureCode =
  | "auth_failed"
  | "tls_failed"
  | "unreachable"
  | "rejected"
  | "identity_changed"
  | "failed";

export interface ProviderConnection {
  id: string;
  name: string;
  provider_type: string;
  provider_name: string;
  category: string;
  implementation_status: ImplementationStatus;
  capabilities: string[];
  config: Record<string, unknown>;
  credential_id: string | null;
  /** The credential's name and kind; its value never reaches the browser. */
  credential: { id: string; name: string; kind: string } | null;
  endpoint: string | null;
  tls_mode: TlsMode;
  tls_detail: string | null;
  /** Configuration fields that cannot change while the connection owns machines. */
  identity_fields: string[];
  /** What the last successful validation reached (an account, a project, a Docker engine). */
  validated_identity: Record<string, string> | null;
  status: "unknown" | "connected" | "error";
  status_code: ValidationFailureCode | null;
  status_message: string | null;
  last_validated_at: string | null;
  /** The latest validation operation; it may still be running. */
  validation: { operation_id: string; status: OperationStatus; created_at: string; finished_at: string | null } | null;
  created_at: string;
  machine_count: number;
  /** Only on the single-connection endpoint. */
  machines: {
    id: string;
    name: string;
    lifecycle_state: string;
    connectivity_status: string;
    provisioned: boolean;
    provider_checked_at: string | null;
    provider_problems: { code: string; message: string }[] | null;
  }[] | null;
}

export interface Endpoint {
  host: string;
  port: number;
}

export interface DiscoveredMachine {
  external_id: string;
  name: string;
  addresses: { type: string; address: string }[];
  power_state: string;
  hardware: { cpu_cores?: number | null; memory_mb?: number | null; architecture?: string | null } | null;
  os: { family?: string | null; distribution?: string | null; version?: string | null } | null;
  provider_metadata: Record<string, string>;
  ssh_endpoint: Endpoint | null;
  kube_api_endpoint: Endpoint | null;
  importable: boolean;
  /** Carries the platform's ownership marker; only then does an import get power, network and destroy. */
  managed: boolean;
  inventory_machine: string | null;
}

export interface NetworkHost {
  address: string;
  port: number;
  banner: string;
  os_hint: string | null;
  hostname: string | null;
  /** The SSH endpoint's machine (older scans only have this). */
  registered_as: string | null;
  /** A machine registered at this endpoint, or known to have this address. */
  inventory?: { machine_id: string; name: string; match: "endpoint" | "address" } | null;
}

export type ScanOutcome = "ssh" | "refused" | "timed_out" | "unreachable" | "not_ssh" | "skipped";

/** `result` of a `network.discover` operation. */
export interface NetworkScanResult {
  hosts: NetworkHost[];
  /** Every target that is not an SSH server, as "address:port", by outcome (newer scans). */
  targets?: Partial<Record<Exclude<ScanOutcome, "ssh">, string[]>>;
  counts?: Partial<Record<ScanOutcome, number>>;
  scanned: number;
  total?: number;
  complete?: boolean;
  stopped?: "cancelled";
  ranges: string[];
  ports: number[];
  timeout_seconds?: number;
}

export interface NetworkDiscoveryLimits {
  max_probes: number;
  max_ranges: number;
  max_ports: number;
  default_ports: number[];
  timeout_seconds: { min: number; max: number; default: number };
  concurrency: number;
  scans_per_user: number;
  public_ranges_allowed: boolean;
  credentials_sent: boolean;
}

export interface MachineRegister {
  name: string;
  host: string;
  port?: number | null;
  username?: string | null;
  credential_id: string;
  host_key_fingerprint?: string | null;
}

export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
    details: Record<string, unknown>;
    request_id: string | null;
  };
}
