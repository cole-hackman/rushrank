export type PNMDetails = {
  id: string;
  name: string;
  major?: string | null;
  year?: string | null;
  hometown?: string | null;
  photo_url?: string | null;
  tags?: string[];
  attendance_count?: number;
  total_events?: number;
  yes_percentage?: number;
  favorite_count?: number;
  voteBreakdown?: {
    yes: number;
    no: number;
    unknown: number;
  };
  recentNotes?: Array<{
    id: string;
    body: string;
    created_at: string;
  }>;
};

type Fetcher = <T>(path: string) => Promise<T>;

/**
 * Everything the compare screen shows for the chosen PNMs.
 *
 * One request per PNM for the profile, one per PNM for notes, and one for the
 * roster, which carries the attendance and vote figures. A PNM whose profile
 * fails to load is left out; missing notes or roster figures fall back to
 * empty and zero.
 */
export async function loadComparison(
  pnmIds: string[],
  chapterId: string,
  fetcher: Fetcher,
): Promise<PNMDetails[]> {
  const [profiles, roster] = await Promise.all([
    Promise.all(
      pnmIds.map((id) =>
        fetcher<any>(`/pnms/${id}`).catch((e) => {
          console.error(`Failed to load PNM ${id}:`, e);
          return null;
        }),
      ),
    ),
    fetcher<any[]>(`/pnms?chapter_id=${chapterId}`).catch(() => []),
  ]);

  const statsById = new Map<string, any>(
    (Array.isArray(roster) ? roster : []).map((p) => [p.id, p]),
  );

  return Promise.all(
    profiles
      .filter((p) => p !== null)
      .map(async (pnm) => {
        const notes = await fetcher<any[]>(`/pnms/${pnm.id}/notes`).catch(() => []);
        const stats = statsById.get(pnm.id);
        return {
          ...pnm,
          attendance_count: stats?.attendance_count || 0,
          total_events: stats?.total_events || 0,
          yes_percentage: stats?.yes_percentage || 0,
          favorite_count: stats?.favorite_count || 0,
          recentNotes: (Array.isArray(notes) ? notes : []).slice(0, 2).map((n) => ({
            id: n.id,
            body: n.body,
            created_at: n.created_at,
          })),
        };
      }),
  );
}
