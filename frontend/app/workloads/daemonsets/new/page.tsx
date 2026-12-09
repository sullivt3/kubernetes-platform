import type { Metadata } from "next";

import { NewDaemonSetPage } from "@/features/workloads/deployment-form";

export const metadata: Metadata = { title: "New DaemonSet" };

export default function Page() {
  return <NewDaemonSetPage />;
}
