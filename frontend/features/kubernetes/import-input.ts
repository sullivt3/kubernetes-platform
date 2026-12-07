export const MAX_KUBECONFIG_BYTES = 512 * 1024;

export function validateKubeconfigInput(text: string): string | null {
  if (!text.trim()) return "Enter a kubeconfig or load a file.";
  if (new TextEncoder().encode(text).length > MAX_KUBECONFIG_BYTES) return "Kubeconfig is too large (max 512 KiB).";
  return null;
}

export async function readKubeconfigFile(file: Pick<File, "size" | "text">): Promise<string> {
  if (file.size > MAX_KUBECONFIG_BYTES) throw new Error("Kubeconfig is too large (max 512 KiB).");
  let text: string;
  try { text = await file.text(); } catch { throw new Error("Could not read the kubeconfig file. Try again or paste its contents."); }
  const error = validateKubeconfigInput(text);
  if (error) throw new Error(error);
  return text;
}

export function suggestName(context: string): string {
  return context.toLowerCase().replace(/[^a-z0-9-]+/g, "-").slice(0, 63).replace(/^-+|-+$/g, "") || "cluster";
}
