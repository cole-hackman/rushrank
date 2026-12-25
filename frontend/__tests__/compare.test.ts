import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, it, vi } from "vitest";
import { loadComparison } from "@/lib/compare";

const roster = [
  { id: "a", attendance_count: 3, total_events: 4, yes_percentage: 75, favorite_count: 2 },
  { id: "b", attendance_count: 1, total_events: 4, yes_percentage: 40, favorite_count: 0 },
  { id: "c", attendance_count: 0, total_events: 4, yes_percentage: 0, favorite_count: 1 },
];

function fakeApi(overrides: Record<string, () => unknown> = {}) {
  const calls: string[] = [];
  const fetcher = async <T,>(p: string): Promise<T> => {
    calls.push(p);
    if (overrides[p]) return overrides[p]() as T;
    if (p.startsWith("/pnms?chapter_id=")) return roster as T;
    if (p.endsWith("/notes")) {
      return [1, 2, 3].map((n) => ({ id: `n${n}`, body: `note ${n}`, created_at: "t", extra: 1 })) as T;
    }
    return { id: p.split("/")[2], name: `PNM ${p.split("/")[2]}` } as T;
  };
  return { calls, fetcher };
}

describe("loadComparison", () => {
  it("downloads the roster once, however many PNMs are compared", async () => {
    const { calls, fetcher } = fakeApi();
    const result = await loadComparison(["a", "b", "c"], "chap", fetcher);

    expect(calls.filter((c) => c.startsWith("/pnms?chapter_id="))).toHaveLength(1);
    // 3 profiles, 3 notes lists, 1 roster.
    expect(calls).toHaveLength(7);
    expect(result.map((p) => p.id)).toEqual(["a", "b", "c"]);
    expect(result[0]).toMatchObject({ attendance_count: 3, yes_percentage: 75, favorite_count: 2 });
    expect(result[0].recentNotes).toEqual([
      { id: "n1", body: "note 1", created_at: "t" },
      { id: "n2", body: "note 2", created_at: "t" },
    ]);
  });

  it("leaves out a PNM whose profile fails and keeps the rest", async () => {
    const error = vi.spyOn(console, "error").mockImplementation(() => {});
    const { fetcher } = fakeApi({
      "/pnms/b": () => {
        throw new Error("gone");
      },
    });
    const result = await loadComparison(["a", "b", "c"], "chap", fetcher);
    expect(result.map((p) => p.id)).toEqual(["a", "c"]);
    error.mockRestore();
  });

  it("falls back to zeros and no notes when the roster or notes fail", async () => {
    const { fetcher } = fakeApi({
      "/pnms?chapter_id=chap": () => {
        throw new Error("down");
      },
      "/pnms/a/notes": () => {
        throw new Error("down");
      },
    });
    const [a] = await loadComparison(["a", "b"], "chap", fetcher);
    expect(a).toMatchObject({
      attendance_count: 0,
      total_events: 0,
      yes_percentage: 0,
      favorite_count: 0,
      recentNotes: [],
    });
  });
});

describe("compare page", () => {
  // The page once built the id list afresh on every render and listed it as an
  // effect dependency, so each finished load started the next one: hundreds of
  // requests a second for as long as the tab stayed open.
  it("derives the id list from the query string with useMemo", () => {
    const source = readFileSync(
      path.resolve(__dirname, "../app/(dashboard)/compare/page.tsx"),
      "utf8",
    );
    expect(source).toMatch(/const pnmIds = useMemo\(/);
    expect(source).toMatch(/\[idsParam\]/);
  });
});
