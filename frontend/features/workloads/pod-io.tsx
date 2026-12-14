"use client";

import "@xterm/xterm/css/xterm.css";

import { Pause, Play, RefreshCw, TerminalSquare } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { StatusPill } from "@/components/common/status";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { fetchLogs, logStreamUrl, terminalUrl, type ContainerStateRow } from "@/lib/api/workloads";
import { FOLLOW_TAIL_MAX, LOG_STATE_TONE, appendBounded, containerLabel, followEnd, logProblem, terminalClose, type LogProblem } from "./operations";

export function ContainerSelect({ containers, value, onChange, label = "Container" }: { containers: ContainerStateRow[]; value: string; onChange: (v: string) => void; label?: string }) {
  if (containers.length <= 1) return <span className="font-mono text-xs text-muted-foreground" aria-label={label}>{containers[0] ? containerLabel(containers[0]) : value || "no container"}</span>;
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger className="h-8 w-56" aria-label={label}><SelectValue /></SelectTrigger>
      <SelectContent>{containers.map((c) => <SelectItem key={c.name} value={c.name}>{containerLabel(c)}</SelectItem>)}</SelectContent>
    </Select>
  );
}

const PROBLEM_CLASS = { info: "text-muted-foreground", warning: "text-amber-300", error: "text-red-300" } as const;

/**
 * Pod logs: a bounded snapshot (tail / previous / timestamps) or a live follow of exactly the
 * chosen container. Follow streams close when the tab, Pod, container or dialog changes.
 */
export function PodLogs({ clusterId, namespace, pod, uid, containers }: { clusterId: string; namespace: string; pod: string; uid?: string; containers: ContainerStateRow[] }) {
  const initial = containers.find((c) => c.type === "regular") ?? containers[0];
  const [container, setContainer] = useState(initial?.name ?? "");
  const [tail, setTail] = useState(500);
  const [previous, setPrevious] = useState(false);
  const [timestamps, setTimestamps] = useState(false);
  const [follow, setFollow] = useState(false);
  const [lines, setLines] = useState<string[]>([]);
  const [dropped, setDropped] = useState(0);
  const [truncated, setTruncated] = useState(false);
  const [problem, setProblem] = useState<LogProblem | null>(null);
  const [ended, setEnded] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const box = useRef<HTMLPreElement>(null);
  const request = useRef<AbortController | null>(null);
  const shown = useRef<string[]>([]);
  const show = useCallback((next: string[]) => {
    shown.current = next;
    setLines(next);
  }, []);
  const followTail = Math.min(tail, FOLLOW_TAIL_MAX);

  const load = useCallback(async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setProblem(null);
    setEnded(null);
    try {
      const snapshot = await fetchLogs(clusterId, namespace, pod, { container, tail, previous, timestamps, uid }, controller.signal);
      if (controller.signal.aborted) return;
      show(snapshot.text ? snapshot.text.replace(/\n$/, "").split("\n") : []);
      setDropped(0);
      setTruncated(snapshot.truncated);
      setLoaded(true);
    } catch (e) {
      if (controller.signal.aborted) return;
      show([]);
      setLoaded(false);
      setProblem(logProblem(e));
    } finally {
      if (request.current === controller) setLoading(false);
    }
  }, [clusterId, namespace, pod, uid, container, tail, previous, timestamps, show]);

  // After a follow session stops, keep its lines and end notice until the options change or Refresh is used.
  const latestLoad = useRef(load);
  const keptFor = useRef<typeof load | null>(null);
  useEffect(() => {
    latestLoad.current = load;
  }, [load]);

  useEffect(() => {
    if (follow || keptFor.current === load) return;
    const timer = window.setTimeout(() => void load(), 0);
    return () => {
      window.clearTimeout(timer);
      request.current?.abort();
    };
  }, [follow, load]);

  useEffect(() => {
    if (!follow) return;
    const source = new EventSource(logStreamUrl(clusterId, namespace, pod, { container, tail: followTail, timestamps, uid }));
    let pending: string[] = [];
    const drain = () => {
      if (!pending.length) return;
      const next = appendBounded(shown.current, pending);
      pending = [];
      show(next.lines);
      if (next.dropped) setDropped((d) => d + next.dropped);
    };
    const flush = window.setInterval(drain, 200);
    const stop = (message: string | null, failure?: LogProblem) => {
      source.close();
      drain();
      if (failure) setProblem(failure);
      setEnded(message);
      setFollow(false);
    };
    source.addEventListener("open", () => { pending = []; show([]); setDropped(0); setTruncated(false); setProblem(null); setEnded(null); });
    source.addEventListener("line", (event) => { pending.push(JSON.parse((event as MessageEvent<string>).data) as string); });
    source.addEventListener("error", (event) => {
      const data = (event as MessageEvent<string>).data;
      if (data) {
        const body = JSON.parse(data) as { message: string; log_state?: string };
        const state = body.log_state && body.log_state in LOG_STATE_TONE ? (body.log_state as LogProblem["state"]) : "error";
        stop(null, { state, message: body.message });
      } else stop("The log stream could not be opened or was interrupted. Follow again to retry.");
    });
    source.addEventListener("end", (event) => {
      const data = (event as MessageEvent<string>).data;
      const reason = data ? (JSON.parse(data) as { reason?: string }).reason : undefined;
      source.close();
      drain();
      setEnded((current) => current ?? followEnd(reason));
      setFollow(false);
    });
    return () => {
      window.clearInterval(flush);
      source.close();
      drain();
      keptFor.current = latestLoad.current;
    };
  }, [follow, clusterId, namespace, pod, uid, container, followTail, timestamps, show]);

  useEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [lines]);

  const chosen = containers.find((c) => c.name === container);
  const empty = problem ? "" : loading ? "Loading…" : follow ? "Waiting for new log lines…" : loaded ? (previous ? "The previous instance wrote no log output in this range." : "The container has written no log output in this range.") : "";
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <ContainerSelect containers={containers} value={container} onChange={(v) => { setFollow(false); setContainer(v); }} />
        <Select value={String(tail)} onValueChange={(v) => setTail(Number(v))} disabled={follow}>
          <SelectTrigger className="h-8 w-32" aria-label="Lines"><SelectValue /></SelectTrigger>
          <SelectContent>{[100, 500, 2000, 10000].map((n) => <SelectItem key={n} value={String(n)}>last {n}</SelectItem>)}</SelectContent>
        </Select>
        <label className="flex items-center gap-1.5" title={chosen && !chosen.previous_logs ? "This container has not restarted, so there is no previous instance" : undefined}>
          <input type="checkbox" checked={previous} disabled={follow} onChange={(e) => setPrevious(e.target.checked)} /> previous instance
        </label>
        <label className="flex items-center gap-1.5"><input type="checkbox" checked={timestamps} disabled={follow} onChange={(e) => setTimestamps(e.target.checked)} /> timestamps</label>
        <div className="ml-auto flex gap-2">
          {!follow && <Button variant="outline" size="sm" disabled={loading} onClick={() => void load()}><RefreshCw /> Refresh</Button>}
          <Button size="sm" variant={follow ? "secondary" : "outline"} disabled={!follow && previous} title={previous ? "A previous instance has stopped; only the current instance can be followed" : undefined} onClick={() => setFollow((f) => !f)}>
            {follow ? <><Pause /> Stop following</> : <><Play /> Follow</>}
          </Button>
          {follow && <StatusPill tone="success">live</StatusPill>}
        </div>
      </div>
      {follow && tail > FOLLOW_TAIL_MAX && <p className="text-xs text-muted-foreground">Following starts from the last {FOLLOW_TAIL_MAX} lines (the follow limit), then adds new lines.</p>}
      {problem && <p role="status" className={`text-sm ${PROBLEM_CLASS[LOG_STATE_TONE[problem.state]]}`}>{problem.message}</p>}
      {ended && <p role="status" className="text-xs text-muted-foreground">{ended}</p>}
      {truncated && <p className="text-xs text-amber-300">Only the most recent 2 MiB of this log were returned; older lines are not shown.</p>}
      {dropped > 0 && <p className="text-xs text-muted-foreground">{dropped.toLocaleString()} older line(s) were dropped from this view to keep it bounded.</p>}
      <pre ref={box} aria-label="Log output" className="h-[420px] overflow-auto rounded-md border border-border bg-black/50 p-3 font-mono text-xs leading-relaxed whitespace-pre-wrap">
        {lines.length ? lines.join("\n") : empty}
      </pre>
      <p className="text-xs text-muted-foreground">Logs are shown exactly as the application wrote them and may contain sensitive data; the platform does not filter them.</p>
    </div>
  );
}

type TerminalState = "idle" | "connecting" | "open" | "ended" | "refused" | "lost";
const TERMINAL_TONE: Record<TerminalState, "success" | "info" | "neutral" | "warning" | "danger"> = { idle: "neutral", connecting: "info", open: "success", ended: "neutral", refused: "danger", lost: "warning" };

/** Interactive shell in one running regular container (xterm.js ↔ platform WebSocket ↔ Kubernetes exec). */
export function PodTerminal({ clusterId, namespace, pod, uid, containers }: { clusterId: string; namespace: string; pod: string; uid?: string; containers: ContainerStateRow[] }) {
  const regular = containers.filter((c) => c.type === "regular");
  const [container, setContainer] = useState((regular.find((c) => c.state === "running") ?? regular[0])?.name ?? "");
  const [session, setSession] = useState(0);
  const [state, setState] = useState<TerminalState>("idle");
  const [notice, setNotice] = useState<string | null>(null);
  const host = useRef<HTMLDivElement>(null);
  const chosen = regular.find((c) => c.name === container);
  const notRunning = chosen && chosen.state !== "running" && chosen.state !== "unknown";

  useEffect(() => {
    if (session === 0 || !host.current) return;
    let disposed = false;
    let cleanup = () => {};
    void (async () => {
      const [{ Terminal }, { FitAddon }] = await Promise.all([import("@xterm/xterm"), import("@xterm/addon-fit")]);
      if (disposed || !host.current) return;
      const term = new Terminal({ cursorBlink: true, fontSize: 13, theme: { background: "#0a0a0a" }, convertEol: false, scrollback: 2000 });
      const fit = new FitAddon();
      term.loadAddon(fit);
      term.open(host.current);
      fit.fit();
      setState("connecting");
      setNotice(null);
      let exited = false;
      const ws = new WebSocket(terminalUrl(clusterId, namespace, pod, container, uid));
      const sendResize = () => ws.readyState === WebSocket.OPEN && ws.send(JSON.stringify({ type: "resize", cols: term.cols, rows: term.rows }));
      ws.onopen = () => {
        setState("open");
        sendResize();
        term.focus();
      };
      ws.onmessage = (event) => {
        const message = JSON.parse(event.data as string) as { type: string; data?: string; message?: string; status?: string };
        if (message.type === "output" && message.data) term.write(message.data);
        else if (message.type === "exit") {
          exited = true;
          setNotice(`Session ended: ${message.status}${message.message ? ` – ${message.message}` : ""}.`);
          term.write(`\r\n\x1b[33m[session ended: ${message.status}${message.message ? ` – ${message.message}` : ""}]\x1b[0m\r\n`);
        } else if (message.type === "error" && message.message) {
          exited = true;
          setNotice(message.message);
          term.write(`\r\n\x1b[31m${message.message}\x1b[0m\r\n`);
        }
      };
      ws.onclose = (event) => {
        if (disposed) return;
        const explained = terminalClose(event.code, event.reason);
        if (event.code >= 4000) {
          setState("refused");
          setNotice(explained);
        } else if (exited || event.code === 1000) setState("ended");
        else {
          setState("lost");
          setNotice(explained);
        }
      };
      const input = term.onData((data) => ws.readyState === WebSocket.OPEN && ws.send(JSON.stringify({ type: "input", data })));
      const resized = term.onResize(sendResize);
      const observer = new ResizeObserver(() => fit.fit());
      observer.observe(host.current);
      cleanup = () => {
        observer.disconnect();
        input.dispose();
        resized.dispose();
        ws.close();
        term.dispose();
      };
    })();
    return () => {
      disposed = true;
      cleanup();
    };
  }, [session, clusterId, namespace, pod, uid, container]);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <ContainerSelect containers={regular} value={container} label="Shell container" onChange={(v) => { setContainer(v); setSession(0); setState("idle"); setNotice(null); }} />
        <Button size="sm" onClick={() => setSession((s) => s + 1)} disabled={state === "connecting" || !regular.length}>
          <TerminalSquare /> {state === "open" ? "Reconnect" : state === "idle" ? "Open shell" : "Open again"}
        </Button>
        <StatusPill tone={TERMINAL_TONE[state]}>{state}</StatusPill>
        <span className="ml-auto text-xs text-muted-foreground">Sessions are audited (not their contents) and limited to 1 hour.</span>
      </div>
      {notRunning && <p className="text-xs text-amber-300">This container is {chosen.reason ?? chosen.state}; the shell is refused until it runs.</p>}
      {notice && <p role="status" className={state === "refused" ? "text-sm text-red-300" : "text-sm text-muted-foreground"}>{notice}</p>}
      <div ref={host} className="h-[420px] rounded-md border border-border bg-[#0a0a0a] p-2" />
      {session === 0 && <p className="text-xs text-muted-foreground">Starts /bin/bash, or /bin/sh when bash is not available. Init and ephemeral containers are not offered. Nothing reconnects automatically.</p>}
    </div>
  );
}
