import type { Metadata } from "next";
import { DashboardPage } from "@/components/pages";
import { titleFor } from "@/lib/routes";

// The layout's title.template does not apply to a page in the same segment as the layout, so the home route spells it out.
export const metadata: Metadata = { title: { absolute: `${titleFor("/")} · NightShift` } };

export default function Page() {
  return <DashboardPage />;
}
