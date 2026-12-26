"use client";
import { useCallback, useEffect, useState, type ComponentProps, type ComponentType } from "react";
import { Button } from "@/ui/components/Button";
import type { QrScanner } from "@/components/events/QrScanner";

type Props = ComponentProps<typeof QrScanner>;

/**
 * The QR scanner, downloaded when it is first shown.
 *
 * The scanner brings a QR decoding library that is larger than the rest of a
 * check-in screen, so it is not part of the page. Venue Wi-Fi being what it
 * is, a failed download is an ordinary state here: it offers a retry and
 * leaves the rest of the screen (search and the manual list) working. A page
 * left open across a deploy asks for a file that is gone, which only a reload
 * fixes, so the message says that too.
 */
export function LazyQrScanner(props: Props) {
  const [Scanner, setScanner] = useState<ComponentType<Props> | null>(null);
  const [failed, setFailed] = useState(false);

  const load = useCallback(() => {
    setFailed(false);
    import("@/components/events/QrScanner")
      .then((m) => setScanner(() => m.QrScanner))
      .catch(() => setFailed(true));
  }, []);

  useEffect(load, [load]);

  if (Scanner) return <Scanner {...props} />;

  if (failed) {
    return (
      <div className="flex flex-col items-center gap-3 py-6 text-center">
        <p className="text-sm text-beta-gray">
          The scanner didn&apos;t load. Check your connection and try again. If it still
          doesn&apos;t load, reload the page, or check in by name instead.
        </p>
        <Button variant="neutral-secondary" onClick={load}>
          Try again
        </Button>
      </div>
    );
  }

  return <p className="py-6 text-center text-sm text-beta-gray">Loading scanner…</p>;
}
