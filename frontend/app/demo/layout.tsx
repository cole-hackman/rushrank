import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Demo",
  description:
    "Open a read-only demo chapter that has already been through rush.",
};

export default function DemoLayout({ children }: { children: React.ReactNode }) {
  return children;
}
