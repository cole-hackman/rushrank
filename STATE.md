# STATE

Read this first. Rewritten each session by /handoff, never appended to.

## Now (2026-11-12)

RushRank (fraternity rush voting; Next.js `frontend/`, FastAPI `python_server/`, Supabase Postgres; Vercel + Render). Real pilot chapter data is in production and this repository is public.

`main` is `14afd67` (PR #22, merged 2026-11-11). Open PRs, all awaiting Cole:
- #23 `fix/public-site-url` into `main`, then a stack, each into the one before it: #24 `fix/security-hardening` (includes `supabase/migrations/0019_rls_deny_all.sql`, not applied to production), #25 `feat/no-decision-fixes`, #26 `feat/live-session`, #27 `feat/reminders-self-checkin`. Merge in that order.
- #28 `fix/remove-hardcoded-db-url` into `main`: removes a hardcoded database connection string default from `db/scripts/add_memberships.py`.
- This PR (`docs/state-and-ship-policy`): adds this file and the ship policy in `CLAUDE.md`.

## Next

1. Cole rotates the production database password in the Supabase dashboard. The old value is still in git history and on every remote branch; PR #28 only stops new copies.
2. Cole checks row-level security on the production tables in the Supabase dashboard (no migration on `main` enables it), then decides when to apply `0019` from #24.
3. Cole reviews and merges the #23 to #27 stack, then confirms the Render backend is up (see Landmines).

## Decisions

Recorded in `CLAUDE.md` before 2026-11-12 and copied here word for word; no dated decision log exists yet.
- `supabase/migrations/` is the single source of truth. Apply every file in numeric order.
- Migrations are append-only and numerically ordered; create the next file rather than editing past ones.
- Routes are mounted under both `/api/v1` (canonical) and `/api` (backward compat) — keep this dual mount when adding routes.
- Set `NEXT_PUBLIC_API_BASE_URL` with no trailing slash and no `/api`.
- The live stack is `frontend/` + `python_server/`. Do not use root `npm run dev`/`build`.

## Landmines

- Production backend: one request to `https://rushrank-backend.onrender.com/health` timed out at 40 s on 2026-11-12. The `Warm Backend` workflow is `disabled_manually` (checked with `gh workflow list --all`). Service name and state are unconfirmed.
- No committed migration on `main` enables row-level security (only commented lines at `supabase/migrations/0002_views_indexes.sql:120` and `:124`). `CLAUDE.md` and the landing page still describe RLS as in place. Production state is unknown. Details: `docs/reboot-2026-11/07-proposals.md`.
- `DEPLOYMENT.md:68` and `:71` name `rushrank-frontend.vercel.app`, which returns 404; the live site is `https://rushrank.vercel.app`.
- Untracked and local-only, never push to this public repo: `.audit/`, `CAPACITY_PLAYBOOK.md`, and local branch `wip/marketing-and-server-updates-2026-08-08` (unpushed on purpose; holds a private report).
- Route tests are thin (audit of 2026-10-18: 7 of 10 test bodies in `test_auth.py` were `pass`); not rechecked since.
- Merging the #23 to #27 stack deploys to production (Vercel and Render). The frontend and backend must both be on the new commit for live voting over the socket.

## Verify

`https://rushrank.vercel.app` loads and the sign-in page is reachable; backend `/health/db` answers 200; the PR's `backend` and `frontend` checks are green. Local: `cd frontend && npm run typecheck && npm run lint`, `cd python_server && pytest`. Ship rules: `CLAUDE.md`, "Ship policy".
