import type { Metadata } from "next";
import { ReportPage } from "@/components/pages";
import { titleFor } from "@/lib/routes";

export const metadata: Metadata = { title: titleFor("/report") };

export default function Page() {
  return <ReportPage />;
}
