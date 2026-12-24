# STATE

Read this first. Rewritten each session by /handoff, never appended to.

## Now (2026-12-21)

RushRank (fraternity rush voting; Next.js `frontend/`, FastAPI `python_server/`, Supabase Postgres; Vercel + Render). Real pilot chapter data is in production and this repository is public.

`main` history was rewritten on 2026-12-21. PRs #28 to #31 are merged, including `0019_enable_rls_public_tables.sql` and `0020_fix_memberships_policy_recursion.sql`; #29 and #30 say both are applied to production. The production database password was rotated on 2026-12-21.

Open PRs, all awaiting Cole: #23 `fix/public-site-url` into `main`, then a stack, each into the one before it: #24 `fix/security-hardening`, #25 `feat/no-decision-fixes`, #26 `feat/live-session`, #27 `feat/reminders-self-checkin`. Merge in that order.

## Next

1. `0019_rls_deny_all.sql` (#24) is renumbered to `0021_rls_deny_all.sql` (2026-12-24). It is NOT applied to production: `0019`/`0020` on `main` already enable row-level security there, and `0021` adds the grant revocation on top. `0020_self_check_in.sql` in #27 still needs the next free number.
2. Cole reviews and merges the #23 to #27 stack, then confirms the Render backend is up (see Landmines).
3. #24 also adds `.claude/settings.json`: keep the union of its deny rules and the ones on `main`.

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
- Merging the #23 to #27 stack deploys to production (Vercel and Render). The frontend and backend must both be on the new commit for live voting over the socket.

## Verify

`https://rushrank.vercel.app` loads and the sign-in page is reachable; backend `/health/db` answers 200; the PR's `backend` and `frontend` checks are green. Local: `bash scripts/check.sh`. Ship rules: `CLAUDE.md`, "Ship policy".
