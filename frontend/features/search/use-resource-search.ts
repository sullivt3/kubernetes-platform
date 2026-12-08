"use client";
import { useEffect, useState } from "react";
import { apiRequest } from "@/lib/api/client";
import type { SearchKind, SearchReport } from "@/lib/api/resource-search";

/** Each input/scope change aborts its predecessor and immediately hides old rows. */
export function useResourceSearch(text: string, cluster: string | undefined, kind: SearchKind | "all", eligible: boolean, context: string) {
  const [attempt, setAttempt] = useState(0);
  const term = text.trim();
  const key = JSON.stringify([term, cluster, kind, context, attempt]);
  const [state, setState] = useState<{ key: string; pending?: boolean; data?: SearchReport; error?: Error }>({ key: "" });
  useEffect(() => {
    if (!eligible) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      setState({ key, pending: true });
      void apiRequest<SearchReport>("/search/resources", { signal: controller.signal, query: { q: term, cluster_id: cluster, kind: kind === "all" ? undefined : kind, limit: 50 } })
        .then((data) => { if (!controller.signal.aborted) setState({ key, data }); })
        .catch((error: Error) => { if (!controller.signal.aborted) setState({ key, error }); });
    }, 300);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [key, term, cluster, kind, eligible]);
  const current = eligible && state.key === key ? state : undefined;
  return { data: current?.data, error: current?.error, pending: eligible && (!current || current.pending), retry: () => setAttempt((n) => n + 1) };
}
