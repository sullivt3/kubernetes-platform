import type { Metadata } from "next";
import { Suspense } from "react";
import { Skeleton } from "@/components/ui/skeleton";
import { ResourceResult } from "@/features/search/resource-result";
export const metadata: Metadata = { title: "Resource search result" };
export default function Page() {
  return <Suspense fallback={<Skeleton className="h-64" />}><ResourceResult /></Suspense>;
}
