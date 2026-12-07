import type { Metadata } from "next";

import { HelpPage } from "@/features/help/help";
import "@/features/help/help.css";

export const metadata: Metadata = { title: "Help & documentation" };

export default function Page() {
  return <HelpPage />;
}
