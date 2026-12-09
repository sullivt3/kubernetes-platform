import type { Metadata } from "next";

import { NewCronJobPage } from "@/features/workloads/deployment-form";

export const metadata: Metadata = { title: "New CronJob" };

export default function Page() {
  return <NewCronJobPage />;
}
