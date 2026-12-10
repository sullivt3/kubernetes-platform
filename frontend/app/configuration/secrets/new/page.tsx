import type { Metadata } from "next";

import { NewSecretPage } from "@/features/workloads/config-form";

export const metadata: Metadata = { title: "New Secret" };

export default function Page() {
  return <NewSecretPage />;
}
