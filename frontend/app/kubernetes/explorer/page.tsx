import type { Metadata } from "next";

import { ApiExplorerPage } from "@/features/explorer/explorer";

export const metadata: Metadata = { title: "API explorer" };

export default function Page() {
  return <ApiExplorerPage />;
}
