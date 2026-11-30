import type { Metadata } from "next";
import { ConsolePage } from "@/components/pages";
import { titleFor } from "@/lib/routes";

export const metadata: Metadata = { title: titleFor("/console") };

export default function Page() {
  return <ConsolePage />;
}
