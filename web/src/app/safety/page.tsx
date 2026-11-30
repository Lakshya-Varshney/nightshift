import type { Metadata } from "next";
import { SafetyPage } from "@/components/pages";
import { titleFor } from "@/lib/routes";

export const metadata: Metadata = { title: titleFor("/safety") };

export default function Page() {
  return <SafetyPage />;
}
