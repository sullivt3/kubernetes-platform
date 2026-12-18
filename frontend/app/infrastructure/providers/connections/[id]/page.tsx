import type { Metadata } from "next";

import { ConnectionDetail } from "@/features/infrastructure/connection-detail";

export const metadata: Metadata = { title: "Provider connection" };

export default async function Page({ params }: PageProps<"/infrastructure/providers/connections/[id]">) {
  const { id } = await params;
  return <ConnectionDetail id={id} />;
}
