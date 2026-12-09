import type { Metadata } from "next";

import { NewPodPage } from "@/features/workloads/deployment-form";

export const metadata: Metadata = { title: "New pod" };

export default function Page() {
  return <NewPodPage />;
}
