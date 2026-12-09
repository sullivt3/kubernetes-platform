import type { Metadata } from "next";

import { NewReplicaSetPage } from "@/features/workloads/deployment-form";

export const metadata: Metadata = { title: "New ReplicaSet" };

export default function Page() {
  return <NewReplicaSetPage />;
}
