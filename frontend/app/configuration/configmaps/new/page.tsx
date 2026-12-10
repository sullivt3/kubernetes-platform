import type { Metadata } from "next";

import { NewConfigMapPage } from "@/features/workloads/config-form";

export const metadata: Metadata = { title: "New ConfigMap" };

export default function Page() {
  return <NewConfigMapPage />;
}
