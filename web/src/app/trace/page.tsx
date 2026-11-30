import type { Metadata } from "next";
import { TracePage } from "@/components/pages";
import { titleFor } from "@/lib/routes";

export const metadata: Metadata = { title: titleFor("/trace") };

export default function Page() {
  return <TracePage />;
}
