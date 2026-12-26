"use client";
/**
 * Comparison Page
 * 
 * Features:
 * - Side-by-side comparison of 2-5 PNMs
 * - Responsive grid layout
 * - Shows key stats, vote breakdown, notes
 * - Export functionality
 */
import { useEffect, useMemo, useState } from "react";
import { useSearchParams, useRouter } from "next/navigation";
import { api, getChapterId } from "@/lib/api";
import { useToast } from "@/components/ToastProvider";
import { Button } from "@/ui/components/Button";
import { PNMComparisonCard } from "@/components/compare/PNMComparisonCard";
import { ArrowLeft, Download } from "lucide-react";
import { cn } from "@/lib/utils";
import { loadComparison, type PNMDetails } from "@/lib/compare";

export default function ComparePage() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const { toast } = useToast();
  const [pnms, setPnms] = useState<PNMDetails[]>([]);
  const [loading, setLoading] = useState(true);
  const [chapterId, setChapterId] = useState<string | null>(null);
  // Bumped by Retry to load the same selection again.
  const [attempt, setAttempt] = useState(0);

  const idsParam = searchParams.get("ids");
  // Memoised on the query string: a new array each render would re-run the
  // loading effect below after every load, which refetched without end.
  const pnmIds = useMemo(
    () => (idsParam ? idsParam.split(",").filter(Boolean) : []),
    [idsParam],
  );

  useEffect(() => {
    (async () => {
      try {
        const cid = await getChapterId();
        setChapterId(cid);
      } catch (e: any) {
        toast({ title: "Failed to load chapter", description: e?.message });
      }
    })();
  }, [toast]);

  useEffect(() => {
    if (pnmIds.length === 0) {
      toast({ title: "No PNMs selected", description: "Please select 2-5 PNMs to compare" });
      router.push("/pnms");
      return;
    }

    if (pnmIds.length < 2 || pnmIds.length > 5) {
      toast({
        title: "Invalid selection",
        description: "Please select 2-5 PNMs to compare",
      });
      router.push("/pnms");
      return;
    }

    if (!chapterId) return;

    let cancelled = false;
    setLoading(true);
    loadComparison(pnmIds, chapterId, api)
      .then((data) => {
        if (!cancelled) setPnms(data);
      })
      .catch((e: any) => {
        if (!cancelled) toast({ title: "Failed to load comparison data", description: e?.message });
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [pnmIds, chapterId, attempt]);

  const handleExport = () => {
    const params = new URLSearchParams();
    params.set("ids", pnmIds.join(","));
    router.push(`/exports?${params.toString()}`);
  };

  if (pnmIds.length === 0 || pnmIds.length < 2 || pnmIds.length > 5) {
    return null; // Will redirect
  }

  return (
    <div className="flex w-full flex-col gap-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-4">
          <button
            onClick={() => router.push("/pnms")}
            className="rounded-lg p-2 text-beta-gray hover:bg-beta-navy/10 hover:text-beta-navy"
          >
            <ArrowLeft className="h-5 w-5" />
          </button>
          <div>
            <h1 className="text-2xl font-bold text-beta-navy">Compare PNMs</h1>
            <p className="text-sm text-beta-gray mt-1">
              Comparing {pnms.length} PNM{pnms.length !== 1 ? "s" : ""}
            </p>
          </div>
        </div>
        <Button icon={<Download className="h-4 w-4" />} onClick={handleExport}>
          Export
        </Button>
      </div>

      {/* Comparison Grid */}
      {loading ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 2xl:grid-cols-5">
          {pnmIds.map((id) => (
            <PNMComparisonCard key={id} pnm={{} as PNMDetails} loading={true} />
          ))}
        </div>
      ) : pnms.length === 0 ? (
        <div className="flex h-48 items-center justify-center rounded-xl border border-beta-gray/30 bg-white">
          <div className="text-center text-beta-gray">
            <p>Failed to load PNM data</p>
            <Button
              variant="neutral-secondary"
              onClick={() => setAttempt((n) => n + 1)}
              className="mt-4"
            >
              Retry
            </Button>
          </div>
        </div>
      ) : (
        <div
          className={cn(
            "grid gap-4",
            pnms.length === 2 && "grid-cols-1 md:grid-cols-2",
            pnms.length === 3 && "grid-cols-1 md:grid-cols-2 lg:grid-cols-3",
            pnms.length === 4 && "grid-cols-1 md:grid-cols-2 lg:grid-cols-4",
            pnms.length === 5 && "grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5"
          )}
        >
          {pnms.map((pnm) => (
            <PNMComparisonCard key={pnm.id} pnm={pnm} />
          ))}
        </div>
      )}
    </div>
  );
}

