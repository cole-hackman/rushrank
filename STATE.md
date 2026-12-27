# STATE

Read this first. Rewritten each session by /handoff, never appended to.

## Now (2026-12-25)

RushRank (fraternity rush voting; Next.js `frontend/`, FastAPI `python_server/`, Supabase Postgres; Vercel + Render). Real pilot chapter data is in production and this repository is public.

Seven PRs are open, all awaiting Cole. Four are from the 2026-12-25 cleanup pass, each with green `backend` and `frontend` checks and independent of the others (they merge in any order, and cleanly with #25 to #27): #41 dead code and unused dependencies, #42 performance (touches every database call through the pool, so review it as such), #43 tests (removes three test files that tested no app code, adds real auth and vote tests), #44 SEO metadata (touches `app/login/` markup). The other three are #25, #26 and #27, which are stacked; the migration in #27 is already renumbered to `0022`, the next free number.

`0019` and `0020` are applied to production. `0021_rls_deny_all.sql` is merged; whether it is applied was last checked on 2026-12-24 (it was not) and not rechecked since.

## Next

1. Cole reviews and merges #41 to #44, then decides on #25 to #27.
2. Fix `scripts/local_stack.py`: on `main` its seed step stops because `e2e/guard.py` rejects a database URL with the host in the query string. Connecting over 127.0.0.1 passes the guard. (Recorded 2026-12-24, not rechecked.)
3. Decide the site's own logo: the icon, `logo.png` and any share image are still one fraternity's emblem, so #44 sets no share image.

## Decisions

Recorded in `CLAUDE.md` before 2026-11-12 and copied here word for word; no dated decision log exists yet.
- `supabase/migrations/` is the single source of truth. Apply every file in numeric order.
- Migrations are append-only and numerically ordered; create the next file rather than editing past ones.
- Routes are mounted under both `/api/v1` (canonical) and `/api` (backward compat) — keep this dual mount when adding routes.
- Set `NEXT_PUBLIC_API_BASE_URL` with no trailing slash and no `/api`.
- The live stack is `frontend/` + `python_server/`. Do not use root `npm run dev`/`build`.

## Landmines

- Local branches ending `-old-history`, and any branch or checkout cut before the history rewrites of 2026-12-21 and 2026-12-25, must not be pushed or merged. Work from a fresh worktree of `origin/main`. (#25 to #27 were rewritten too and are on the new history.)
- Production backend sleeps when idle: a cold request to `/health/db` took 20 to 40 s on 2026-12-25. The `tools/keep-warm` Cloudflare Worker keeps it awake once Cole deploys it; the `Warm Backend` workflow is off.
- Untracked and local-only, never push to this public repo: `.audit/`, `CAPACITY_PLAYBOOK.md`, and local branch `wip/marketing-and-server-updates-2026-08-08` (unpushed on purpose; holds a private report).
- `bash scripts/check.sh frontend` runs `npm ci` whenever the lockfile is newer than `node_modules`. In a worktree whose `node_modules` is a symlink to another checkout, that rewrites the other checkout's packages: run lint, typecheck, test and build by hand there.
- Every merge to `main` deploys the frontend to production. For live voting over the socket the frontend and backend must both be on the new commit.

## Verify

`https://rushrank.vercel.app` loads and the sign-in page is reachable; backend `/health/db` answers 200; the PR's `backend` and `frontend` checks are green. Local: `bash scripts/check.sh`. Ship rules: `CLAUDE.md`, "Ship policy".
