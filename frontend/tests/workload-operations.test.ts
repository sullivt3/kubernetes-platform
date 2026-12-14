import { describe, expect, it } from "vitest";

import {
  actionProgress, containerRows, appendBounded, containerLabel, errorText, followEnd, logProblem, newRunToken, rejectionCauses, terminalClose,
} from "@/features/workloads/operations";
import { ApiError } from "@/lib/api/client";

describe("log states", () => {
  it("keeps the server's log state distinct from denial and outages", () => {
    expect(logProblem(new ApiError(409, "invalid_state", "no previous", { log_state: "no_previous" }))).toEqual({ state: "no_previous", message: "no previous" });
    expect(logProblem(new ApiError(409, "invalid_state", "waiting", { log_state: "not_started" })).state).toBe("not_started");
    expect(logProblem(new ApiError(403, "permission_denied", "denied", { log_state: "denied" })).state).toBe("denied");
    expect(logProblem(new ApiError(403, "permission_denied", "no role")).state).toBe("denied");
    expect(logProblem(new ApiError(503, "cluster_unreachable", "down")).state).toBe("unavailable");
    expect(logProblem(new ApiError(422, "validation_failed", "bad", { log_state: "made_up" })).state).toBe("error");
    expect(logProblem(new Error("network")).state).toBe("error");
  });

  it("explains why a follow session ended", () => {
    expect(followEnd("time")).toMatch(/15-minute/);
    expect(followEnd("limit")).toMatch(/16 MiB/);
    expect(followEnd("access")).toMatch(/sign-in, permission or cluster access/);
    expect(followEnd("ended")).toMatch(/container stopped/);
    expect(followEnd(undefined)).toMatch(/closed/);
  });
});

describe("bounded log buffer", () => {
  it("drops the oldest lines past the line limit", () => {
    const { lines, dropped } = appendBounded(["a", "b"], ["c", "d"], 3, 1000);
    expect(lines).toEqual(["b", "c", "d"]);
    expect(dropped).toBe(1);
  });

  it("drops the oldest lines past the character limit", () => {
    const { lines, dropped } = appendBounded(["x".repeat(10)], ["y".repeat(10), "z".repeat(10)], 100, 25);
    expect(lines).toEqual(["y".repeat(10), "z".repeat(10)]);
    expect(dropped).toBe(1);
  });

  it("keeps everything within both limits", () => {
    expect(appendBounded(["a"], ["b"], 10, 10)).toEqual({ lines: ["a", "b"], dropped: 0 });
  });
});

describe("containers", () => {
  it("labels init, ephemeral and non-running containers", () => {
    const row = { name: "setup", type: "init" as const, state: "terminated", reason: "Completed", started: true, previous_logs: false, restarts: 0 };
    expect(containerLabel(row)).toBe("setup (init) · Completed");
    expect(containerLabel({ ...row, name: "app", type: "regular", state: "running", reason: null })).toBe("app");
  });

  it("falls back to declared names when the Pod status was not returned", () => {
    expect(containerRows(undefined, ["app"])).toEqual([{ name: "app", type: "regular", state: "unknown", started: true, previous_logs: true, restarts: 0 }]);
    const states = [{ name: "app", type: "regular" as const, state: "running", started: true, previous_logs: false, restarts: 0 }];
    expect(containerRows(states, ["ignored"])).toBe(states);
  });
});

describe("terminal close codes", () => {
  it("distinguishes refusals, revoked access and a lost connection", () => {
    expect(terminalClose(1000, "")).toBeNull();
    expect(terminalClose(4403, "session or permission changed")).toMatch(/access changed/);
    expect(terminalClose(4403, "origin not allowed")).toBe("Refused: origin not allowed.");
    expect(terminalClose(4409, "Container 'app' is not running")).toMatch(/not running/);
    expect(terminalClose(4422, "")).toMatch(/invalid terminal target/);
    expect(terminalClose(4401, "")).toMatch(/sign in again/);
    expect(terminalClose(1006, "")).toMatch(/nothing reconnects automatically/);
  });
});

describe("action progress", () => {
  const object = (generation: number, observed?: number) => ({ metadata: { generation }, status: observed === undefined ? {} : { observedGeneration: observed } });

  it("separates acceptance from what the controller observed", () => {
    expect(actionProgress({ label: "Scale", generation: 4 }, object(4, 3))).toBe("accepted");
    expect(actionProgress({ label: "Scale", generation: 4 }, object(4))).toBe("accepted");
    expect(actionProgress({ label: "Scale", generation: 4 }, object(5, 5))).toBe("observed");
    expect(actionProgress({ label: "Scale", generation: 4 }, object(2, 2))).toBe("replaced");
    expect(actionProgress({ label: "Scale" }, object(4, 4))).toBe("accepted");
  });
});

describe("rejections", () => {
  const error = new ApiError(422, "validation_failed", "Kubernetes rejected the change: spec.ports[0].nodePort: outside the cluster's valid node port range (30000-32767). Submitted values and raw messages are withheld.", {
    fields: ["spec.ports[0].nodePort", "spec.type"],
    causes: [{ field: "spec.ports[0].nodePort", reason: "FieldValueInvalid", message: "outside the cluster's valid node port range (30000-32767)" }, { bogus: true }],
  });

  it("names only fields the message does not already name", () => {
    expect(errorText(error)).toMatch(/node port range \(30000-32767\)\..* Fields: spec\.type$/);
    expect(errorText(new Error("plain"))).toBe("plain");
    expect(errorText("x")).toMatch(/Inspect current state/);
  });

  it("lists value-free causes only", () => {
    expect(rejectionCauses(error)).toEqual([{ field: "spec.ports[0].nodePort", reason: "FieldValueInvalid", message: "outside the cluster's valid node port range (30000-32767)" }]);
    expect(rejectionCauses(new Error("x"))).toEqual([]);
  });
});

describe("run tokens", () => {
  it("are 12 lowercase letters or digits, as the server requires", () => {
    expect(newRunToken()).toMatch(/^[a-z0-9]{12}$/);
    expect(newRunToken(() => 0)).toBe("aaaaaaaaaaaa");
    expect(newRunToken(() => 0.999)).toBe("999999999999");
  });
});
