import type { Metadata } from "next";

import { NewJobPage } from "@/features/workloads/deployment-form";

export const metadata: Metadata = { title: "New Job" };

export default function Page() {
  return <NewJobPage />;
}
