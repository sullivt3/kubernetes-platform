"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ErrorState } from "@/components/common/page";
import { useCan } from "@/components/providers/auth";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api/client";

type Hook = { id: string; provider: string; enabled: boolean; path: string };

export function Webhook({ path }: { path: string }) {
  const admin = useCan("organization.manage");
  const hook = useQuery({ queryKey: ["gitops-webhook", path], queryFn: () => api.get<Hook | null>(path + "/webhook") });
  return <details className="space-y-3 rounded border p-3"><summary className="cursor-pointer text-sm font-medium">Push webhook · {hook.data?.enabled ? "Enabled" : "Disabled"}</summary>
    <p className="text-sm text-muted-foreground">Authenticated pushes schedule the existing approved automation policy. Paused automation stays paused. Deliveries are deduplicated for seven days.</p>
    {hook.data && <p className="break-all text-sm">Provider: {hook.data.provider} · Endpoint path: <code>{hook.data.path}</code>. Prefix with your publicly reachable HTTPS platform address.</p>}
    {hook.isError && <ErrorState error={hook.error} />}
    {admin && !hook.isPending && <HookForm key={hook.data?.id ?? "new"} path={path} hook={hook.data ?? null} changed={() => { void hook.refetch(); }} />}
  </details>;
}

function HookForm({ path, hook, changed }: { path: string; hook: Hook | null; changed: () => void }) {
  const [provider, setProvider] = useState(hook?.provider ?? "github");
  const [enabled, setEnabled] = useState(hook?.enabled ?? true);
  const [secret, setSecret] = useState("");
  const save = useMutation({ mutationFn: () => api.put(path + "/webhook", { provider, enabled, ...(secret ? { secret } : {}) }), onSuccess: () => { setSecret(""); changed(); } });
  return <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
    <label className="block text-sm">Webhook provider<select aria-label="Webhook provider" className="h-9 w-full rounded border bg-background px-2" value={provider} onChange={(e) => setProvider(e.target.value)}><option value="github">GitHub</option><option value="gitlab">GitLab</option><option value="generic">Generic signed push</option></select></label>
    <label className="block text-sm">Webhook secret<Input type="password" autoComplete="new-password" minLength={32} maxLength={256} required={!hook || provider !== hook.provider} placeholder={hook ? "Leave blank to preserve; enter to rotate" : "Random secret, at least 32 characters"} value={secret} onChange={(e) => setSecret(e.target.value)} /></label>
    <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />Enable signed push notifications</label>
    <p className="text-xs text-muted-foreground">Secrets are encrypted and never returned. Configure the same secret with your provider. Use push events and JSON payloads. GitHub uses HMAC-SHA256; GitLab requires HTTPS and its secret token. Generic signing instructions are in the GitOps guide.</p>
    <Button variant="outline" disabled={save.isPending}>Save webhook</Button>{save.isError && <ErrorState error={save.error} />}{save.isSuccess && <p role="status" className="text-sm">Webhook saved.</p>}
  </form>;
}
