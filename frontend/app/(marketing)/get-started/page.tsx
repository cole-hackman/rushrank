import type { Metadata } from "next";
import { SignupWizard } from "@/components/marketing/SignupWizard";
import { SITE_NAME } from "@/lib/site";

const description =
  "Set up your chapter on RushRank with your fraternity, school and email address. A sign-in link finishes the setup.";

export const metadata: Metadata = {
  title: "Get started",
  description,
  alternates: { canonical: "/get-started" },
  openGraph: {
    type: "website",
    siteName: SITE_NAME,
    locale: "en_US",
    url: "/get-started",
    title: "Get started",
    description,
  },
};

export const dynamic = "force-dynamic";

export default function GetStartedPage() {
  return <SignupWizard />;
}
