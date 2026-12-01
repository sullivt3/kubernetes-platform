"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { ErrorState } from "@/components/common/page";
import { SearchableChoice } from "@/components/common/searchable-choice";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api/client";
import { useClusterNamespaces } from "@/lib/api/kube";

type Reviewed = { id: string; name: string; action: string; image: string; source_sha256: string; contract_sha256: string; certificate_expires_at: string; ca_expires_at: string; replicas: number; expires_at: string };
type Bundle = { source: string; contract: unknown; ca_pem: string; namespace: string; service_name: string; path: string; port: number; image: string; source_sha256: string };
type History = { id: string; category: string; operation_id: string | null; progress: { deployment?: { done?: boolean } }; summary: { revision?: string; service_name?: string; namespace?: string; action?: string } };

export function GeneratedConverter({ clusterId, base, name, uid, snapshot, versions, onUseService }: {
  clusterId: string; base: string; name: string; uid: string; snapshot: { content_hash: string }; versions: { name: string }[];
  onUseService: (value: Bundle) => void;
}) {
  const [action, setAction] = useState("install"); const [namespace, setNamespace] = useState("default"); const [service, setService] = useState("converter");
  const [source, setSource] = useState(""); const [target, setTarget] = useState(""); const [mapping, setMapping] = useState('{"message":"text","count":"replicas"}');
  const [image, setImage] = useState(""); const [replicas, setReplicas] = useState(2); const [rollback, setRollback] = useState(""); const [cleanup, setCleanup] = useState("");
  const [review, setReview] = useState<Reviewed | null>(null); const [confirm, setConfirm] = useState(false); const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null); const [operation, setOperation] = useState<string | null>(null); const [bundle, setBundle] = useState<Bundle | null>(null);
  const epoch = useRef(0); useEffect(() => () => { epoch.current += 1; }, []);
  const namespaces = useClusterNamespaces(clusterId);
  const capabilities = useQuery({ queryKey: ["converter-capabilities", clusterId], queryFn: () => api.get<{ image: string }>(base + "/conversion-service-capabilities") });
  const history = useQuery({ queryKey: ["converter-history", clusterId, name], queryFn: () => api.get<History[]>(base + "/definition-operations", { name }), refetchInterval: 10000 });
  const reset = () => { epoch.current += 1; setReview(null); setBundle(null); setConfirm(false); setBusy(false); setError(null); };
  const preview = async () => {
    const request = ++epoch.current; setBusy(true); setError(null); setReview(null); setBundle(null);
    try {
      const result = await api.post<Reviewed>(base + "/conversion-service-reviews", { name, expected_uid: uid, expected_hash: snapshot.content_hash, action, namespace, service_name: service,
        source_version: source || versions[0]?.name, target_version: target || versions[1]?.name, mapping: action === "install" ? JSON.parse(mapping) : {}, image: image || capabilities.data?.image, replicas,
        rollback_review_id: action === "rollback" ? rollback : null, cleanup_review_id: action === "remove" && cleanup ? cleanup : null });
      if (request === epoch.current) setReview(result);
    } catch (e) { if (request === epoch.current) setError(e); } finally { if (request === epoch.current) setBusy(false); }
  };
  const execute = async () => {
    const request = epoch.current; setBusy(true); setError(null);
    try { const result = await api.post<{ id: string }>(base + "/automation-run", { category: "conversion_service", review_id: review?.id, confirm: name }); if (request === epoch.current) { setOperation(result.id); setConfirm(false); void history.refetch(); } }
    catch (e) { if (request === epoch.current) setError(e); } finally { if (request === epoch.current) setBusy(false); }
  };
  const reveal = async () => {
    const request = epoch.current; setError(null);
    try { const result = await api.post<Bundle>(`${base}/conversion-service-reviews/${review?.id}/source/reveal`, {}); if (request === epoch.current) setBundle(result); }
    catch (e) { if (request === epoch.current) setError(e); }
  };
  return <details className="space-y-3 rounded border p-4"><summary className="cursor-pointer font-medium">Generated conversion service</summary>
    <p className="text-sm">Generate and deploy a TLS ConversionReview v1 server using explicit reversible scalar field mappings. This manages the service separately from enabling CRD conversion. Mapped types, constraints, defaults and requiredness must match. Unsupported schemas and lossy conversions are refused.</p>
    <SearchableChoice label="Converter action" value={action} options={[{ value: "install", label: "Install new service" }, { value: "scale", label: "Scale existing service" }, { value: "rotate", label: "Renew serving certificate" }, { value: "rollback", label: "Roll back installed revision" }, { value: "remove", label: "Remove unreferenced service" }]} change={(v) => { setAction(v); reset(); }} />
    <SearchableChoice label="Converter namespace" value={namespace} options={(namespaces.data ?? []).filter((n) => !n.name.startsWith("kube-") && n.name !== "kplatform-monitoring").map((n) => ({ value: n.name, label: n.name }))} change={(v) => { setNamespace(v); reset(); }} />
    <Input aria-label="Generated converter Service name" value={service} onChange={(e) => { setService(e.target.value); reset(); }} />
    {action === "install" && <>
      <SearchableChoice label="Mapping source version" value={source || versions[0]?.name || ""} options={versions.map((v) => ({ value: v.name, label: v.name }))} change={(v) => { setSource(v); reset(); }} />
      <SearchableChoice label="Mapping target version" value={target || versions[1]?.name || ""} options={versions.map((v) => ({ value: v.name, label: v.name }))} change={(v) => { setTarget(v); reset(); }} />
      <label className="block text-sm">Explicit spec field mappings (JSON)<Textarea aria-label="Converter field mappings" value={mapping} onChange={(e) => { setMapping(e.target.value); reset(); }} /></label>
      <label className="block text-sm">Digest-pinned official Python image<Input aria-label="Converter runtime image" value={image || capabilities.data?.image || ""} onChange={(e) => { setImage(e.target.value); reset(); }} /></label>
    </>}
    {["install", "scale"].includes(action) && <label className="block text-sm">Converter replicas<Input aria-label="Converter replicas" type="number" min={1} max={3} value={replicas} onChange={(e) => { setReplicas(Number(e.target.value)); reset(); }} /></label>}
    {action === "rollback" && <SearchableChoice label="Installed converter revision" value={rollback} options={(history.data ?? []).filter((r) => r.category === "conversion_service" && r.summary.namespace === namespace && r.summary.service_name === service && r.progress.deployment?.done).map((r) => ({ value: r.id, label: `${r.summary.action} · ${r.id}` }))} change={(v) => { setRollback(v); reset(); }} />}
    {action === "remove" && <SearchableChoice label="Interrupted install review (optional)" value={cleanup} options={[{ value: "", label: "Use current installed revision" }, ...(history.data ?? []).filter((r) => r.category === "conversion_service" && r.summary.namespace === namespace && r.summary.service_name === service && r.summary.action === "install" && r.operation_id).map((r) => ({ value: r.id, label: r.id }))]} change={(v) => { setCleanup(v); reset(); }} />}
    <p className="text-xs text-muted-foreground">Serving certificates last 90 days; the private CA lasts one year. Renewal retains the CA. Replace an expiring CA using a parallel service and separately reviewed CRD cutover. Removal refuses any referencing CRD. Accepted resources remain after failure or cancellation; no forced deletion.</p>
    <Button variant="outline" disabled={busy} onClick={() => void preview()}>Review generated converter</Button>
    {review && <div className="space-y-2 rounded border p-3"><h4 className="font-medium">Reviewed generated converter</h4><p className="text-sm">{review.action} · {namespace}/{service} · {review.replicas} replicas</p><p className="break-all text-xs">Image: {review.image}<br />Source SHA-256: {review.source_sha256}<br />Contract SHA-256: {review.contract_sha256}</p><p className="text-xs">Certificate expires {new Date(review.certificate_expires_at).toLocaleDateString()} · review expires {new Date(review.expires_at).toLocaleTimeString()}</p><div className="flex gap-2"><Button disabled={busy} onClick={() => setConfirm(true)}>Confirm generated converter</Button><Button variant="outline" onClick={() => void reveal()}>Reveal source and public CA</Button></div></div>}
    {bundle && <div className="space-y-2 rounded border p-3"><p className="text-sm">Revealed bundle contains source, contract and public CA; no private keys.</p><Button variant="outline" onClick={() => { const url = URL.createObjectURL(new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" })); const a = document.createElement("a"); a.href = url; a.download = "conversion-source.json"; a.click(); URL.revokeObjectURL(url); }}>Download converter source bundle</Button><Button variant="outline" onClick={() => onUseService(bundle)}>Use Service and CA in webhook form</Button></div>}
    {operation && <Link className="block text-sm underline" href={`/operations/${operation}`}>View generated converter operation</Link>}
    {error !== null && <ErrorState error={error} />}{namespaces.isError && <ErrorState error={namespaces.error} />}{capabilities.isError && <ErrorState error={capabilities.error} />}{history.isError && <ErrorState error={history.error} />}
    <ConfirmDialog open={confirm} onOpenChange={setConfirm} title="Apply generated converter lifecycle?" description="Apply the reviewed service resources. This does not enable CRD conversion or migrate storage. Accepted changes remain after cancellation or failure. Review source/image provenance and back up custom resources before changing conversion behavior." confirmText={name} confirmLabel="Apply generated converter" pending={busy} onConfirm={() => void execute()} />
  </details>;
}
