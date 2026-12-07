import { describe, expect, it } from "vitest";

import guide from "@/features/help/guide.json";
import { searchExcerpt, searchGuide, searchTerms, type HelpChapter } from "@/features/help/search";
import { pagePermission } from "@/lib/api/identity";

const sample: HelpChapter[] = [
  { id: "unrelated", title: "Charts", subtitle: "Daily operations", parts: [{ id: "chart", title: "Chart notes", text: "That chart has changed.", html: "" }] },
  { id: "ha", title: "HA environments", subtitle: "Availability", parts: [{ id: "replicas", title: "Control planes", text: "Use independent hosts with redundant replicas.", html: "" }, { id: "storage", title: "Storage", text: "Back up durable volumes.", html: "" }] },
];

describe("Help search", () => {
  it("finds partial words without case sensitivity and requires every query term", () => {
    expect(searchGuide(sample, "INDEPEND host")[0].parts.map((p) => p.id)).toEqual(["replicas"]);
    expect(searchGuide(sample, "independent volumes")).toEqual([]);
  });
  it("matches short acronyms as words, not inside unrelated words", () => {
    expect(searchGuide(sample, "HA").map((r) => r.chapter.id)).toEqual(["ha"]);
    expect(searchGuide(sample, "HA")[0].parts).toHaveLength(2);
  });
  it("normalizes spaces, punctuation and accents without treating input as a regex", () => {
    expect(searchTerms("  Réplicas / HA HA ")).toEqual(["replicas", "ha"]);
    expect(searchGuide(sample, "[.*]")).toEqual([]);
    expect(searchGuide(sample, "<script>alert(1)</script>")).toEqual([]);
    expect(searchGuide(sample, "   ")).toEqual([]);
  });
  it("prioritizes the dedicated topic and keeps only matching content sections", () => {
    const results = searchGuide(guide.chapters, "Helm");
    expect(results[0].chapter.id).toBe("helm");
    expect(searchGuide(guide.chapters, "high availability").slice(0, 2).map((r) => r.chapter.id)).toEqual(["ha-cluster", "ha-management"]);
    const targeted = searchGuide(guide.chapters, "kubectl localhost");
    expect(targeted.some((r) => r.chapter.id === "troubleshooting")).toBe(true);
    expect(targeted.some((r) => r.chapter.id === "crds")).toBe(false);
  });
  it("creates a bounded excerpt near the actual match", () => {
    const source = "Introduction. ".repeat(30) + "Needle appears here. " + "More content. ".repeat(30);
    const excerpt = searchExcerpt(source, "needle");
    expect(excerpt).toContain("Needle");
    expect(excerpt.startsWith("…")).toBe(true);
    expect(excerpt.length).toBeLessThanOrEqual(222);
  });
  it("keeps guide coverage and resource reads available to the existing viewer role", () => {
    expect(guide.chapters).toHaveLength(23);
    expect(new Set(guide.chapters.map((c) => c.id)).size).toBe(23);
    expect(guide.chapters.every((c) => c.parts.length && c.parts.every((p) => p.html && p.text))).toBe(true);
    expect(pagePermission("/help")).toBe("clusters.read");
  });
});
