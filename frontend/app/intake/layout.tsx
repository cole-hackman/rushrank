import type { Metadata } from "next";
import { SITE_NAME } from "@/lib/site";

const description =
  "Add your details as a potential new member of a chapter on RushRank.";

export const metadata: Metadata = {
  title: "PNM intake form",
  description,
  openGraph: {
    type: "website",
    siteName: SITE_NAME,
    locale: "en_US",
    url: "/intake",
    title: "PNM intake form",
    description,
  },
};

export default function IntakeLayout({ children }: { children: React.ReactNode }) {
  return children;
}
