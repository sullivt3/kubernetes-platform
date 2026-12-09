import type { Metadata } from "next";

import { NewServicePage } from "@/features/workloads/service-form";

export const metadata: Metadata = { title: "New Service" };

export default function Page() {
  return <NewServicePage />;
}
