import type { Metadata } from "next";
import { GatePage } from "@/components/pages";
import { titleFor } from "@/lib/routes";

export const metadata: Metadata = { title: titleFor("/gate") };

export default function Page() {
  return <GatePage />;
}
