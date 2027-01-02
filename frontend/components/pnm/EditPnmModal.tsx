"use client";

import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { api } from "@/lib/api";
import { useToast } from "@/components/ToastProvider";
import { Button } from "@/ui/components/Button";

const FIELDS = [
  { key: "name", label: "Name", type: "text" },
  { key: "email", label: "Email", type: "email" },
  { key: "phone", label: "Phone", type: "tel" },
  { key: "major", label: "Major", type: "text" },
  { key: "hometown", label: "Hometown", type: "text" },
  { key: "year", label: "Year", type: "text" },
  { key: "fun_fact", label: "Celebrity crush", type: "text" },
] as const;

type Key = (typeof FIELDS)[number]["key"];
export type PnmDetails = { id: string } & Partial<Record<Key, string | null>>;

/** Edit a PNM's details. Sends only what was changed, so two brothers fixing
 *  different fields at once do not undo each other. */
export function EditPnmModal({
  pnm,
  onClose,
  onSaved,
}: {
  pnm: PnmDetails;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { toast } = useToast();
  const [values, setValues] = useState<Record<Key, string>>(
    () => Object.fromEntries(FIELDS.map(({ key }) => [key, pnm[key] ?? ""])) as Record<Key, string>,
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const firstRef = useRef<HTMLInputElement>(null);

  useEffect(() => firstRef.current?.focus(), []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !saving) onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [saving, onClose]);

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    const changes = Object.fromEntries(
      FIELDS.filter(({ key }) => values[key].trim() !== (pnm[key] ?? "")).map(({ key }) => [key, values[key].trim()]),
    );
    if (Object.keys(changes).length === 0) return onClose();
    if (!values.name.trim()) return setError("A PNM needs a name");
    setSaving(true);
    setError(null);
    try {
      const res = await api<{ warning: string | null }>(`/pnms/${pnm.id}`, { method: "PATCH", body: changes });
      toast({ title: "Changes saved", description: res.warning ?? undefined });
      onSaved();
    } catch (err: any) {
      setError(err?.message || "Could not save. Try again.");
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/50 p-4">
      <form
        onSubmit={save}
        noValidate
        role="dialog"
        aria-modal="true"
        aria-labelledby="edit-pnm-title"
        className="flex max-h-full w-full max-w-md flex-col rounded-xl border border-beta-gray/30 bg-white shadow-lg"
      >
        <div className="flex items-center justify-between border-b border-beta-gray/30 p-4">
          <h2 id="edit-pnm-title" className="text-lg font-semibold text-beta-navy">
            Edit details
          </h2>
          <button
            type="button"
            onClick={onClose}
            disabled={saving}
            aria-label="Close"
            className="flex items-center justify-center text-beta-gray hover:text-beta-navy touch:min-h-[44px] touch:min-w-[44px]"
          >
            <X className="h-5 w-5" />
          </button>
        </div>
        <div className="space-y-4 overflow-y-auto p-4">
          {FIELDS.map(({ key, label, type }, i) => (
            <label key={key} className="flex flex-col gap-1 text-sm font-medium text-beta-navy">
              {label}
              <input
                ref={i === 0 ? firstRef : undefined}
                type={type}
                value={values[key]}
                maxLength={1000}
                autoComplete="off"
                onChange={(e) => setValues((v) => ({ ...v, [key]: e.target.value }))}
                className="h-10 rounded-lg border border-beta-gray/60 bg-white px-3 text-base font-normal text-beta-navy focus:ring-2 focus:ring-beta-navy touch:h-11"
              />
            </label>
          ))}
        </div>
        <div className="border-t border-beta-gray/30 p-4">
          {error && (
            <p role="alert" className="mb-3 text-sm text-red-700">
              {error}
            </p>
          )}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="neutral-secondary" onClick={onClose} disabled={saving}>
              Cancel
            </Button>
            <Button type="submit" disabled={saving}>
              {saving ? "Saving…" : "Save"}
            </Button>
          </div>
        </div>
      </form>
    </div>
  );
}
