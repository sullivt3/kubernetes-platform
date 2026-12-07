"use client";

import { useSyncExternalStore } from "react";

let now = Date.now();
let timer: ReturnType<typeof setInterval> | undefined;
const listeners = new Set<() => void>();
function subscribe(listener: () => void) {
  listeners.add(listener);
  now = Date.now();
  if (!timer) timer = setInterval(() => { now = Date.now(); listeners.forEach((notify) => notify()); }, 5000);
  return () => { listeners.delete(listener); if (!listeners.size) { clearInterval(timer); timer = undefined; } };
}
export function useHealthClock() {
  return useSyncExternalStore(subscribe, () => now, () => 0);
}
