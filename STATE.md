# STATE

Read this first. Rewritten each session by /handoff, never appended to.

## Now (2026-12-24)

RushRank (fraternity rush voting; Next.js `frontend/`, FastAPI `python_server/`, Supabase Postgres; Vercel + Render). Real pilot chapter data is in production and this repository is public.

#23 and #24 (the security stack), #34 (verify skill and `scripts/local_stack.py`), #35, #36 (fonts), #38 (README) and #39 (docs answers) are merged. `0019` and `0020` are applied to production; `0021_rls_deny_all.sql` is merged and NOT applied.

Open, awaiting Cole: #37 `fix/export-note-author` (backend), and #25, #26, #27, which are stacked. `0020_self_check_in.sql` in #27 needs the next free number.

## Next

1. Cole reviews and merges #37.
2. Fix `scripts/local_stack.py`: on `main` its seed step stops because `e2e/guard.py` rejects a database URL with the host in the query string. Connecting over 127.0.0.1 passes the guard.
3. Cole decides on #25 to #27.

## Decisions

Recorded in `CLAUDE.md` before 2026-11-12 and copied here word for word; no dated decision log exists yet.
- `supabase/migrations/` is the single source of truth. Apply every file in numeric order.
- Migrations are append-only and numerically ordered; create the next file rather than editing past ones.
- Routes are mounted under both `/api/v1` (canonical) and `/api` (backward compat) — keep this dual mount when adding routes.
- Set `NEXT_PUBLIC_API_BASE_URL` with no trailing slash and no `/api`.
- The live stack is `frontend/` + `python_server/`. Do not use root `npm run dev`/`build`.

## Landmines

- Local branches ending `-old-history`, and any branch cut before the 2026-12-21 rewrite, must not be pushed or merged.
- Production backend: one request to `https://rushrank-backend.onrender.com/health` timed out at 40 s on 2026-11-12. The `Warm Backend` workflow is `disabled_manually` (checked 2026-12-21).
- `DEPLOYMENT.md:68` and `:71` name `rushrank-frontend.vercel.app`, which returned 404 on 2026-11-12; the live site is `https://rushrank.vercel.app`.
- Untracked and local-only, never push to this public repo: `.audit/`, `CAPACITY_PLAYBOOK.md`, and local branch `wip/marketing-and-server-updates-2026-08-08` (unpushed on purpose; holds a private report).
- Route tests are thin (audit of 2026-10-18: 7 of 10 test bodies in `test_auth.py` were `pass`); not rechecked since.
- Every merge to `main` deploys the frontend to production. For live voting over the socket the frontend and backend must both be on the new commit.

## Verify

`https://rushrank.vercel.app` loads and the sign-in page is reachable; backend `/health/db` answers 200; the PR's `backend` and `frontend` checks are green. Local: `bash scripts/check.sh`. Ship rules: `CLAUDE.md`, "Ship policy".
