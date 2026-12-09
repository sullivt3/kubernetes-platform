import type { Metadata } from "next";

import { NewStatefulSetPage } from "@/features/workloads/deployment-form";

export const metadata: Metadata = { title: "New StatefulSet" };

export default function Page() {
  return <NewStatefulSetPage />;
}
