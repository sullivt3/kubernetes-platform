import { describe, expect, it } from "vitest";
import { MAX_KUBECONFIG_BYTES, readKubeconfigFile, suggestName, validateKubeconfigInput } from "@/features/kubernetes/import-input";

describe("cluster import input", () => {
  it("checks actual UTF-8 byte length, including multibyte input", () => {
    expect(validateKubeconfigInput("x".repeat(MAX_KUBECONFIG_BYTES))).toBeNull();
    expect(validateKubeconfigInput("é".repeat(MAX_KUBECONFIG_BYTES / 2 + 1))).toContain("512 KiB");
    expect(validateKubeconfigInput(" \n ")).toContain("Enter");
  });
  it("refuses an oversized file before reading its contents", async () => {
    let read = false;
    await expect(readKubeconfigFile({ size: MAX_KUBECONFIG_BYTES + 1, text: async () => { read = true; return "private"; } })).rejects.toThrow("512 KiB");
    expect(read).toBe(false);
  });
  it("handles empty/unreadable files with content-free errors and accepts valid text", async () => {
    await expect(readKubeconfigFile({ size: 1, text: async () => " " })).rejects.toThrow("Enter");
    await expect(readKubeconfigFile({ size: 1, text: async () => { throw new Error("secret file content"); } })).rejects.toThrow("Could not read");
    await expect(readKubeconfigFile({ size: 4, text: async () => "test" })).resolves.toBe("test");
  });
  it("suggests valid DNS names even when truncation lands on a hyphen", () => {
    expect(suggestName("a".repeat(62) + " b")).toBe("a".repeat(62));
    expect(suggestName("ADMIN@Test Cluster")).toBe("admin-test-cluster");
    expect(suggestName("---")).toBe("cluster");
  });
});
