import type { Metadata } from "next";
import { SITE_NAME } from "@/lib/site";

const description =
  "Interested in rush? Leave your info and someone from the chapter will get in touch.";

export const metadata: Metadata = {
  title: "Interest form",
  description,
  openGraph: {
    type: "website",
    siteName: SITE_NAME,
    locale: "en_US",
    url: "/interest",
    title: "Interested in rush?",
    description,
  },
};

export default function InterestLayout({ children }: { children: React.ReactNode }) {
  return children;
}
