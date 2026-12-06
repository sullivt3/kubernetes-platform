"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useCredentials } from "@/lib/api/hooks";
import { api } from "@/lib/api/client";
import { formatDateTime } from "@/lib/format";

type Form = { destination_id: string | null; name: string; kind: "email" | "webhook"; enabled: boolean; host: string; port: number; tls: "starttls" | "implicit" | "test_plain"; sender: string; recipient: string; url: string; credential_id: string | null; severities: ("warning" | "critical")[]; sources: string[]; send_resolved: boolean; sustain_seconds: number; max_per_hour: number };
const initial: Form = { destination_id: null, name: "", kind: "email", enabled: false, host: "", port: 587, tls: "starttls", sender: "", recipient: "", url: "", credential_id: null, severities: ["warning", "critical"], sources: [], send_resolved: true, sustain_seconds: 60, max_per_hour: 30 };
type Destination = { id: string; name: string; enabled: boolean; scan_status: string; last_scan_at: string | null; configuration: Form & { approved_addresses: string[]; credential_configured: boolean } };
type Delivery = { id: string; destination_id: string; kind: string; status: string; attempts: number; error_code: string | null; created_at: string; completed_at: string | null };
type Review = { id: string; name: string; expires_at: string; notice: string; host: string; port: number; approved_addresses: string[]; payload_fields: string[]; credential_configured: boolean; enabled: boolean };

function Controls({ clusterId }: { clusterId: string }) {
  const base = `/clusters/${clusterId}/notifications`;
  const inventory = useQuery({ queryKey: ["notifications", clusterId], queryFn: () => api.get<{ destinations: Destination[]; deliveries: Delivery[]; retention_days: number }>(base), refetchInterval: 10000 });
  const credentials = useCredentials();
  const [form, setForm] = useState<Form | null>(null);
  const [review, setReview] = useState<Review | null>(null);
  const [confirmReview, setConfirmReview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [action, setAction] = useState<{ destination: Destination; kind: "test" | "pause" | "delete" | "retry"; delivery?: Delivery } | null>(null);
  const change = (patch: Partial<Form>) => { setForm((old) => old ? { ...old, ...patch } : null); setReview(null); setConfirmReview(false); };
  const perform = async (fn: () => Promise<unknown>) => { setBusy(true); try { await fn(); await inventory.refetch(); } catch (error) { toast.error(error instanceof Error ? error.message : "Notification request failed"); } finally { setBusy(false); } };
  return <section className="space-y-4 rounded-lg border p-4">
    <div className="flex items-center justify-between"><h2 className="font-semibold">External notifications</h2><Button variant="outline" size="sm" onClick={() => { setForm({ ...initial }); setReview(null); }}>Add destination</Button></div>
    <p className="text-sm text-muted-foreground">Administrator-reviewed email and HTTPS webhooks. Messages contain alert summaries and cluster names; resource names, evidence and log contents are excluded. Delivery history is retained for 30 days. Unconfirmed deliveries require an explicit retry and can duplicate a message.</p>
    {inventory.isError && <p role="alert">Notification inventory unavailable.</p>}
    {inventory.data?.destinations.map((dest) => <article className="space-y-2 rounded border p-3" key={dest.id}>
      <p><strong>{dest.name}</strong> · {dest.enabled ? "Enabled" : "Paused"} · {dest.configuration.kind} · {dest.configuration.host}:{dest.configuration.port}</p>
      {dest.configuration.tls === "test_plain" && <p className="text-sm text-amber-300">Local test SMTP transport. Delivery to a public mailbox has not been verified.</p>}
      <p className="text-sm text-muted-foreground">{dest.configuration.recipient} · Observation: {dest.scan_status}{dest.last_scan_at ? ` · ${formatDateTime(dest.last_scan_at)}` : ""}</p>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" onClick={() => { setForm({ ...initial, ...Object.fromEntries(Object.keys(initial).map((key) => [key, dest.configuration[key as keyof Form] ?? initial[key as keyof Form]])), tls: dest.configuration.kind === "webhook" ? "starttls" : dest.configuration.tls, destination_id: dest.id, name: dest.name, enabled: dest.enabled, url: "", credential_id: null }); setReview(null); }}>Review changes</Button>
        <Button size="sm" variant="outline" onClick={() => setAction({ destination: dest, kind: "test" })}>Send test</Button>
        {dest.enabled && <Button size="sm" variant="outline" onClick={() => setAction({ destination: dest, kind: "pause" })}>Pause</Button>}
        <Button size="sm" variant="outline" onClick={() => setAction({ destination: dest, kind: "delete" })}>Delete</Button>
      </div>
    </article>)}
    {form && <form className="space-y-3 rounded border p-3" onSubmit={(event) => { event.preventDefault(); void perform(async () => { setReview(await api.post<Review>(base + "/review", form)); }); }}>
      <h3 className="font-medium">{form.destination_id ? "Review destination changes" : "New destination"}</h3>
      <p className="text-xs text-muted-foreground">Supply credentials again when editing. Passwords stay in encrypted Credentials, never in this form. Destination changes cancel queued deliveries and require a fresh transport check.</p>
      <div className="grid gap-3 md:grid-cols-2">
        <label>Name<Input required value={form.name} onChange={(e) => change({ name: e.target.value })} /></label>
        <label>Transport<select className="block w-full rounded border p-2" value={form.kind} onChange={(e) => change({ kind: e.target.value as Form["kind"] })}><option value="email">Email</option><option value="webhook">HTTPS webhook</option></select></label>
        {form.kind === "email" ? <>
          <label>SMTP host<Input required value={form.host} onChange={(e) => change({ host: e.target.value })} /></label>
          <label>Port<Input type="number" min={1} max={65535} value={form.port} onChange={(e) => change({ port: +e.target.value })} /></label>
          <label>TLS<select className="block w-full rounded border p-2" value={form.tls} onChange={(e) => change({ tls: e.target.value as Form["tls"] })}><option value="starttls">STARTTLS required</option><option value="implicit">Implicit TLS</option><option value="test_plain">Local test SMTP capture</option></select></label>
          <label>Sender<Input type="email" required value={form.sender} onChange={(e) => change({ sender: e.target.value })} /></label>
          <label>Recipient<Input type="email" required value={form.recipient} onChange={(e) => change({ recipient: e.target.value })} /></label>
        </> : <label>Webhook URL<Input type="password" autoComplete="off" required placeholder="https://receiver.example/alerts" value={form.url} onChange={(e) => change({ url: e.target.value })} /></label>}
        <label>Encrypted credential<select className="block w-full rounded border p-2" value={form.credential_id || ""} onChange={(e) => change({ credential_id: e.target.value || null })}><option value="">No authentication</option>{credentials.data?.items.filter((c) => c.kind === "generic_token").map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
        <label>Severity<select className="block w-full rounded border p-2" value={form.severities.length === 2 ? "all" : "critical"} onChange={(e) => change({ severities: e.target.value === "all" ? ["warning", "critical"] : ["critical"] })}><option value="all">Warning and critical</option><option value="critical">Critical only</option></select></label>
        <label>Sustain for seconds<Input type="number" min={0} max={3600} value={form.sustain_seconds} onChange={(e) => change({ sustain_seconds: +e.target.value })} /></label>
        <label>Maximum attempts per hour<Input type="number" min={1} max={120} value={form.max_per_hour} onChange={(e) => change({ max_per_hour: +e.target.value })} /></label>
      </div>
      <fieldset className="flex flex-wrap gap-3"><legend className="text-sm">Sources (none selected means all)</legend>{["nodes", "pods", "deployments", "events", "api", "cpu", "memory", "disk", "network", "targets", "certificate", "rules", "backups"].map((source) => <label key={source} className="text-sm"><input type="checkbox" checked={form.sources.includes(source)} onChange={(e) => change({ sources: e.target.checked ? [...form.sources, source] : form.sources.filter((s) => s !== source) })} /> {source}</label>)}</fieldset>
      <label className="block"><input type="checkbox" checked={form.send_resolved} onChange={(e) => change({ send_resolved: e.target.checked })} /> Send resolved alerts after a successful source check</label>
      <label className="block"><input type="checkbox" checked={form.enabled} onChange={(e) => change({ enabled: e.target.checked })} /> Enable ongoing delivery after approval</label>
      <div className="flex gap-2"><Button disabled={busy}>Verify transport and review</Button><Button type="button" variant="outline" onClick={() => { setForm(null); setReview(null); }}>Cancel</Button></div>
      {review && <div className="space-y-2 rounded border p-3"><p>{review.notice}</p><p>Verified destination: {review.host}:{review.port} · {review.approved_addresses.join(", ")}</p><p>Authentication: {review.credential_configured ? "Encrypted credential configured" : "No authentication"}</p><p>Payload: {review.payload_fields.join(", ")}</p><p>{review.enabled ? "Ongoing delivery will be enabled." : "Destination will start paused; explicit tests are allowed."}</p><Button type="button" disabled={busy} onClick={() => setConfirmReview(true)}>Approve destination</Button></div>}
    </form>}
    {!!inventory.data?.deliveries.length && <div className="overflow-x-auto"><h3 className="font-medium">Delivery history</h3><table className="w-full text-left text-sm"><thead><tr><th>Created</th><th>Destination</th><th>Event</th><th>Status</th><th>Attempts</th><th>Result</th><th /></tr></thead><tbody>{inventory.data.deliveries.map((delivery) => { const dest = inventory.data.destinations.find((d) => d.id === delivery.destination_id); return <tr key={delivery.id} className="border-t"><td>{formatDateTime(delivery.created_at)}</td><td>{dest?.name}</td><td>{delivery.kind}</td><td>{delivery.status}</td><td>{delivery.attempts}</td><td>{delivery.error_code || (delivery.completed_at ? formatDateTime(delivery.completed_at) : "—")}</td><td>{dest && ["uncertain", "failed"].includes(delivery.status) && delivery.attempts < 5 && <Button size="sm" variant="outline" onClick={() => setAction({ destination: dest, kind: "retry", delivery })}>Review retry</Button>}</td></tr>; })}</tbody></table></div>}
    <ConfirmDialog key={review?.id} open={confirmReview && !!review} onOpenChange={setConfirmReview} title="Approve notification destination" description="Approve this verified destination, network addresses and message fields. Credentials are frozen in encrypted configuration; rotation requires a fresh review." confirmText={review?.name} confirmLabel="Approve destination" destructive={false} pending={busy} onConfirm={() => { if (review) void perform(async () => { await api.post(base + `/reviews/${review.id}/approve`, { confirm: review.name }); setForm(null); setReview(null); setConfirmReview(false); }); }} />
    <ConfirmDialog key={`${action?.kind}:${action?.delivery?.id || action?.destination.id}`} open={!!action} onOpenChange={(open) => { if (!open) setAction(null); }} title={action?.kind === "retry" ? "Retry notification delivery" : `${action?.kind || "Notification"} destination`} description={action?.kind === "retry" ? "An unconfirmed delivery may already have arrived. Retrying keeps the same message ID but can duplicate it. There are at most five attempts." : action?.kind === "delete" ? "Delete this destination, encrypted configuration and delivery history. Audit metadata remains." : action?.kind === "test" ? "Send one minimal test message to this reviewed destination, even if ongoing delivery is paused." : "Stop ongoing delivery and cancel queued messages. A new configuration review is required to enable it again."} confirmText={action?.destination.name} confirmLabel={action?.kind === "retry" ? "Retry delivery" : "Confirm"} pending={busy} onConfirm={() => { if (action) void perform(async () => { const path = base + `/${action.destination.id}`; if (action.kind === "delete") await api.delete(path, { confirm: action.destination.name }); else await api.post(path + (action.kind === "retry" ? `/deliveries/${action.delivery!.id}/retry` : `/${action.kind}`), { confirm: action.destination.name }); setAction(null); }); }} />
  </section>;
}

export function NotificationControls({ clusterId }: { clusterId: string }) {
  return useCan("organization.manage") ? <Controls key={clusterId} clusterId={clusterId} /> : null;
}
