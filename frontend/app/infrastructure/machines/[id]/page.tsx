import type { Metadata } from "next";
import { MachineResult } from "@/features/search/machine-result";
export const metadata: Metadata = { title: "Machine" };
export default async function Page({ params }: PageProps<"/infrastructure/machines/[id]">) {
  const { id } = await params;
  return <MachineResult id={id} />;
}
