"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useMemo, useState } from "react";
import { stringify } from "yaml";

import { PageHeader, Section } from "@/components/common/page";
import { YamlEditor } from "@/components/common/yaml-editor";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ClusterScope } from "@/features/kubernetes/shared";
import { useCluster } from "@/lib/api/hooks";
import { useClusterNamespaces } from "@/lib/api/kube";
import { useResources, type ApplyResponse, type ExpectedTarget } from "@/lib/api/workloads";
import { cn } from "@/lib/utils";
import { Choice, Field, KVEditor, RowList } from "./deployment-form";
import {
  buildServiceObject,
  newService,
  NODE_PORT_RANGE,
  parseService,
  servicePrefill,
  serviceImmutableChanges,
  usedNodePorts,
  validateService,
  type KV,
  type ServiceInput,
  type ServicePortRow,
  type ServiceType,
} from "./deployment-manifest";
import { workloadHref } from "./workspace-state";
import { YamlApplyPanel } from "./yaml-apply";

const mono = "font-mono text-xs";
const blankPort: ServicePortRow = { name: "", port: "", targetPort: "", protocol: "TCP", nodePort: "" };
const TYPES: [ServiceType, string][] = [
  ["ClusterIP", "ClusterIP (virtual IP inside the cluster)"],
  ["Headless", "Headless (no virtual IP; DNS returns Pod addresses)"],
  ["NodePort", "NodePort (a port on every node)"],
  ["LoadBalancer", "LoadBalancer (external address from a controller)"],
];
const TYPE_TEXT: Record<ServiceType, string> = {
  ClusterIP: "Reachable only inside the cluster, at a virtual IP the cluster assigns and at the DNS name <name>.<namespace>.svc.",
  Headless: "No virtual IP or load balancing: DNS for <name>.<namespace>.svc returns the ready Pod addresses directly. StatefulSets use this for per-Pod DNS names.",
  NodePort: `Also opens each port on every node's address, in the cluster's node port range (by default ${NODE_PORT_RANGE[0]}–${NODE_PORT_RANGE[1]}). Node firewalls must allow it.`,
  LoadBalancer: "Asks a load-balancer controller for an external address. That needs a cloud provider integration or an implementation such as MetalLB in the cluster; the platform does not install one, and without it the address stays pending. Node ports are allocated as well.",
};

export interface ServiceEdit {
  /** Cleaned live object returned by the detail endpoint. */
  base: Record<string, unknown>;
  expectedTarget?: ExpectedTarget;
}

/** Live selector preview: how many Pods in the namespace carry the selector labels now. */
function SelectorPreview({ clusterId, namespace, selector }: { clusterId: string; namespace: string; selector: KV[] }) {
  const pods = useResources(clusterId, "pods", namespace);
  const wanted = selector.filter((r) => r.key);
  if (!wanted.length) return null;
  if (pods.isError) return <p className="text-xs text-muted-foreground">Pods could not be read with your access; the selector is not previewed.</p>;
  if (!pods.data) return null;
  const matching = pods.data.items.filter((p) => wanted.every((r) => (p.labels as Record<string, string> | undefined)?.[r.key] === r.value));
  const ready = matching.filter((p) => { const [a, b] = String(p.ready ?? "").split("/"); return a !== undefined && a === b && a !== "0"; });
  return (
    <p role="status" aria-label="Selector preview" className={cn("text-xs", matching.length ? "text-muted-foreground" : "text-amber-300")}>
      {matching.length
        ? `Preview: ${matching.length} Pod(s) in ${namespace} match now (${ready.length} ready): ${matching.slice(0, 5).map((p) => p.name).join(", ")}${matching.length > 5 ? ", …" : ""}.`
        : `No Pod in ${namespace} has these labels now. The Service will have no endpoints until Pods with them exist.`}
      {pods.data.truncated && " The Pod list was truncated, so the count may be incomplete."}
      {" "}Endpoints after apply are observed on the Service&apos;s detail view.
    </p>
  );
}

/**
 * Standalone Service form. It uses the same builder as a Deployment's optional Service and a
 * StatefulSet's headless Service; edits merge onto the live object, keep allocated fields and
 * end in the same server-bound YAML review used everywhere else.
 */
export function ServiceForm({ clusterId, edit, initial, compact = false, onApplied }: { clusterId: string; edit?: ServiceEdit; initial?: Partial<ServiceInput>; compact?: boolean; onApplied?: (response: ApplyResponse) => void }) {
  const editing = Boolean(edit);
  const namespaces = useClusterNamespaces(editing ? null : clusterId);
  const cluster = useCluster(clusterId);
  const parsed = useMemo(() => (edit ? parseService(edit.base) : null), [edit]);
  const [s, setS] = useState<ServiceInput>(() => parsed?.input ?? { ...newService(), ...initial });
  const [review, setReview] = useState<string | null>(null);
  const [accepted, setAccepted] = useState<ApplyResponse | null>(null);
  const services = useResources(clusterId, "services", "");
  const set = (patch: Partial<ServiceInput>) => setS((prev) => ({ ...prev, ...patch }));
  const object = useMemo(() => buildServiceObject(s, edit?.base), [s, edit]);
  const manifest = useMemo(() => stringify(object), [object]);
  const locked = useMemo(() => (edit ? serviceImmutableChanges(edit.base, object) : []), [edit, object]);
  const used = useMemo(() => usedNodePorts(services.data?.items ?? [], editing ? { name: s.name, namespace: s.namespace } : undefined), [services.data, editing, s.name, s.namespace]);
  const external = s.type === "NodePort" || s.type === "LoadBalancer";
  const lbClassLocked = editing && parsed?.input.type === "LoadBalancer" && Boolean(parsed.input.loadBalancerClass) && s.type === "LoadBalancer";
  const errors = [
    ...validateService(s, editing, edit?.base, { kubernetesVersion: cluster.data?.kubernetes_version ?? null }),
    ...locked.map((path) => path === "spec.clusterIP"
      ? "spec.clusterIP cannot be changed on an existing Service, so it cannot switch between headless and a virtual IP; create a new Service instead (no hidden replacement)"
      : `${path} cannot be changed on an existing LoadBalancer Service; create a new Service instead (no hidden replacement)`),
  ];
  const conflicts = s.ports.filter((p) => p.nodePort && used.has(Number(p.nodePort))).map((p) => `Node port ${p.nodePort} is already used by Service ${used.get(Number(p.nodePort))}; the dry run will refuse it. Leave it blank to have one assigned.`);
  const outOfRange = s.ports.filter((p) => /^\d+$/.test(p.nodePort) && (Number(p.nodePort) < NODE_PORT_RANGE[0] || Number(p.nodePort) > NODE_PORT_RANGE[1]));

  if (parsed?.unsupported) return <p role="note" className="rounded border border-sky-500/30 bg-sky-500/5 p-2 text-sm">{parsed.unsupported} Use the YAML tab.</p>;

  if (review !== null) {
    const href = workloadHref(clusterId, "Service", { namespace: s.namespace, name: s.name.trim(), tab: "overview" });
    return (
      <Section title="Review and apply" description="Edit the generated YAML if needed, run a dry run to validate against the cluster, then apply.">
        <Button variant="ghost" size="sm" className="-ml-2" onClick={() => { setReview(null); setAccepted(null); }}><ArrowLeft /> Back to the form</Button>
        {accepted?.ok && (
          <p role="status" className="rounded border border-emerald-500/30 bg-emerald-500/5 p-2 text-sm">
            Kubernetes accepted the Service. That does not show that Pods are selected, endpoints are ready, DNS resolves or an external address was assigned: those are observed{" "}
            {!editing && href ? <Link className="underline" href={href}>on the Service&apos;s detail view</Link> : "on the Overview tab"}.
          </p>
        )}
        <YamlApplyPanel clusterId={clusterId} initial={review} defaultNamespace={s.namespace} allowNamespace={false} expectedTarget={edit?.expectedTarget} onApplied={(response) => { setAccepted(response); onApplied?.(response); }} />
      </Section>
    );
  }

  return (
    <div className={cn("grid gap-6", !compact && "xl:grid-cols-[1fr_28rem]")}>
      <Card>
        <CardContent className="space-y-6">
          {parsed && parsed.preserved.length > 0 && (
            <div role="note" className="rounded border border-sky-500/30 bg-sky-500/5 p-2 text-xs">
              <p className="font-medium">Kept unchanged (assigned by the cluster or not represented in this form; edit in YAML):</p>
              <ul className="mt-1 list-disc pl-4 text-muted-foreground">{parsed.preserved.map((p) => <li key={p}>{p}</li>)}</ul>
            </div>
          )}
          {editing && <p className="text-xs text-muted-foreground">The cluster IP is fixed after creation. Changing between ClusterIP, NodePort and LoadBalancer keeps it; switching to or from headless needs a new Service. A blank node port keeps the one already allocated.</p>}
          <div className="grid gap-4 md:grid-cols-3">
            <Field label="Name"><Input aria-label="Name" value={s.name} disabled={editing} onChange={(e) => set({ name: e.target.value })} placeholder="web" /></Field>
            <Field label="Namespace">
              {editing ? <Input aria-label="Namespace" value={s.namespace} disabled /> : (
                <Select value={s.namespace} onValueChange={(v) => set({ namespace: v })}>
                  <SelectTrigger className="w-full" aria-label="Namespace"><SelectValue /></SelectTrigger>
                  <SelectContent>{(namespaces.data ?? [{ name: s.namespace }]).map((n) => <SelectItem key={n.name} value={n.name}>{n.name}</SelectItem>)}</SelectContent>
                </Select>
              )}
            </Field>
            <Field label="Type"><Choice label="Service type" value={s.type} onChange={(type) => set({ type })} options={TYPES} /></Field>
          </div>
          <p className="text-xs text-muted-foreground">{TYPE_TEXT[s.type]}</p>
          <div className="grid gap-4 md:grid-cols-2">
            <Field label="Selector (Pod labels)">
              <KVEditor items={s.selector} onChange={(selector) => set({ selector })} placeholder={["label", "value"]} add="Add selector label" />
              <SelectorPreview clusterId={clusterId} namespace={s.namespace} selector={s.selector} />
            </Field>
            <div className="space-y-4">
              <Field label="Service labels"><KVEditor items={s.labels} onChange={(labels) => set({ labels })} placeholder={["label", "value"]} add="Add label" /></Field>
              <Field label="Service annotations"><KVEditor items={s.annotations} onChange={(annotations) => set({ annotations })} placeholder={["annotation", "value"]} add="Add annotation" /></Field>
            </div>
          </div>
          <Field label="Ports">
            <RowList items={s.ports} onChange={(ports) => set({ ports })} blank={blankPort} add="Add port" label="port" render={(p, setP) => <>
              <Input aria-label="Port name" placeholder="name" value={p.name} onChange={(e) => setP({ name: e.target.value })} className={cn(mono, "w-28")} />
              <Input aria-label="Service port" placeholder="80" value={p.port} onChange={(e) => setP({ port: e.target.value })} className={cn(mono, "w-20")} />
              <Input aria-label="Target port" placeholder="same as port, or a name" value={p.targetPort} onChange={(e) => setP({ targetPort: e.target.value })} className={cn(mono, "w-44")} />
              <Choice label="Port protocol" className="w-24" value={p.protocol} onChange={(protocol) => setP({ protocol })} options={[["TCP", "TCP"], ["UDP", "UDP"], ["SCTP", "SCTP"]]} />
              {external && <Input aria-label="Node port" placeholder={p.raw?.nodePort ? `keep ${String(p.raw.nodePort)}` : "assigned"} value={p.nodePort} onChange={(e) => setP({ nodePort: e.target.value })} className={cn(mono, "w-28")} />}
            </>} />
            <p className="text-xs text-muted-foreground">The target port is the container port that receives traffic: a number, or the name of a port declared by the selected Pods&apos; containers (blank means the same number as the Service port). Named target ports that the Pods do not declare get no endpoints.</p>
          </Field>
          {(conflicts.length > 0 || outOfRange.length > 0) && (
            <ul className="space-y-1 text-xs text-amber-300">
              {conflicts.map((c) => <li key={c}>{c}</li>)}
              {outOfRange.map((p) => <li key={p.nodePort}>Node port {p.nodePort} is outside the default range {NODE_PORT_RANGE[0]}–{NODE_PORT_RANGE[1]}; Kubernetes checks the range only when it allocates the port, so the dry run accepts it but apply fails unless this cluster uses another range.</li>)}
            </ul>
          )}
          <div className="grid gap-4 md:grid-cols-3">
            <Field label="Session affinity"><Choice label="Session affinity" value={s.sessionAffinity} onChange={(sessionAffinity) => set({ sessionAffinity })} options={[["None", "None"], ["ClientIP", "ClientIP (same client, same Pod)"]]} /></Field>
            {external && <Field label="External traffic policy"><Choice label="External traffic policy" value={s.externalTrafficPolicy} onChange={(externalTrafficPolicy) => set({ externalTrafficPolicy })} options={[["", "Default (Cluster)"], ["Cluster", "Cluster (any node forwards)"], ["Local", "Local (keep client IP; only nodes with Pods)"]]} /></Field>}
            <Field label="Internal traffic policy"><Choice label="Internal traffic policy" value={s.internalTrafficPolicy} onChange={(internalTrafficPolicy) => set({ internalTrafficPolicy })} options={[["", "Default (Cluster)"], ["Cluster", "Cluster"], ["Local", "Local (same-node Pods only)"]]} /></Field>
            {s.type === "LoadBalancer" && <Field label={lbClassLocked ? "Load balancer class (immutable)" : "Load balancer class"}><Input aria-label="Load balancer class" value={s.loadBalancerClass} disabled={lbClassLocked} onChange={(e) => set({ loadBalancerClass: e.target.value })} placeholder="cluster default implementation" className={mono} /></Field>}
          </div>
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={s.publishNotReadyAddresses} onChange={(e) => set({ publishNotReadyAddresses: e.target.checked })} /> Publish addresses of Pods that are not ready (for peer discovery before readiness)</label>
          <p className="text-xs text-muted-foreground">ExternalName aliases and selectorless Services with hand-made endpoints are YAML-only. Applying a Service never installs a load balancer, DNS or ingress controller.</p>
          {errors.length > 0 && <ul role="alert" className="space-y-1 text-sm text-amber-300/90">{errors.map((e) => <li key={e}>• {e}</li>)}</ul>}
          <div className="flex items-center justify-end gap-3 border-t border-border/60 pt-4">
            {compact && <span className="text-xs text-muted-foreground">The generated YAML is shown for review before anything is applied.</span>}
            <Button disabled={errors.length > 0} onClick={() => setReview(manifest)}>Review YAML</Button>
          </div>
        </CardContent>
      </Card>
      {!compact && (
        <div className="space-y-2">
          <p className="text-sm font-medium">Generated manifest</p>
          <YamlEditor value={manifest} readOnly height="640px" />
        </div>
      )}
    </div>
  );
}

function PrefilledForm({ clusterId }: { clusterId: string }) {
  const params = useSearchParams();
  const fromCluster = params.get("cluster");
  const prefill = fromCluster && fromCluster !== clusterId ? {} : servicePrefill(params);
  return (
    <>
      {params.get("from") && Object.keys(prefill).length > 0 && <p role="status" className="text-sm text-muted-foreground">Prefilled from {params.get("from")}: its selector labels and named container ports. Review them before applying.</p>}
      <ServiceForm clusterId={clusterId} initial={prefill} />
    </>
  );
}

export function NewServicePage() {
  return (
    <div className="space-y-6">
      <Button asChild variant="ghost" size="sm" className="-ml-2"><Link href="/networking/services"><ArrowLeft /> Services</Link></Button>
      <PageHeader eyebrow="Networking" title="New Service" description="Give a set of Pods a stable name and address. The platform generates the manifest, validates it with a server dry run and applies it; endpoints and addresses are observed afterwards." />
      <ClusterScope>{(id) => <Suspense key={id}><PrefilledForm clusterId={id} /></Suspense>}</ClusterScope>
    </div>
  );
}
