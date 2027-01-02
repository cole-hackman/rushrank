"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { useConfirm } from "@/components/ConfirmProvider";
import { useToast } from "@/components/ToastProvider";

/** Takes back a check-in that was a mistake, after asking. */
export function UndoCheckInButton({
  eventId,
  pnmId,
  name,
  onUndone,
}: {
  eventId: string;
  pnmId: string;
  name: string;
  onUndone: () => void;
}) {
  const confirm = useConfirm();
  const { toast } = useToast();
  const [busy, setBusy] = useState(false);

  const undo = async () => {
    const ok = await confirm({
      title: `Undo ${name}'s check-in?`,
      description: "He will no longer count as having come to this event. You can check him in again.",
      confirmLabel: "Undo check-in",
      destructive: true,
    });
    if (!ok) return;
    setBusy(true);
    try {
      await api(`/events/${eventId}/attendance/${pnmId}`, { method: "DELETE" });
      toast({ title: "Check-in undone", description: name });
      onUndone();
    } catch (e: any) {
      toast({ title: "Check-in not undone", description: e?.message });
    } finally {
      setBusy(false);
    }
  };

  return (
    <button
      type="button"
      onClick={undo}
      disabled={busy}
      aria-label={`Undo ${name}'s check-in`}
      className="min-h-[44px] rounded-md px-3 text-sm font-medium text-beta-navy underline underline-offset-2 hover:bg-beta-navy/5 disabled:opacity-50"
    >
      Undo
    </button>
  );
}
