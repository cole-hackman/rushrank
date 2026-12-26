# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

RushRank — fraternity rush management app. Next.js 14 frontend (`frontend/`) + FastAPI Python backend (`python_server/`) + Supabase Postgres.

## Commands

`bash scripts/check.sh` runs every pre-PR check (CI runs the same script). Add `--full` for the read-only e2e suites against a running local stack (`e2e/RUNBOOK.md`).

To see a change work, use the `verify` skill (`.claude/skills/verify/SKILL.md`): `scripts/local_stack.py` runs the whole app on a throwaway database with made-up people. Read `docs/PRODUCT.md`, `docs/DESIGN.md` or `docs/SECURITY.md` before changing behaviour, screens or access rules; review against `REVIEW.md`.

### Frontend (cd `frontend/`)
- `npm run dev` — Next.js dev server on port 3000
- `npm run build` / `npm start`
- `npm run lint` — Next lint
- `npm run typecheck` — `tsc --noEmit`
- `npm run test` — vitest

### Backend (repo root)
- `python run_fastapi.py` — uvicorn on 127.0.0.1:8000 with reload. `BIND_HOST=0.0.0.0` to reach it from another device.
- Direct: `uvicorn python_server.main:app --host 127.0.0.1 --port 8000 --reload`
- The backend refuses a remote `DATABASE_URL` unless `ALLOW_REMOTE_DB=1` is set for that run (Render is exempt). WARNING: with it set, every edit and delete made through the local server changes real chapter data.
- Install deps: `pip install -r python_server/requirements.txt` (or `uv pip install ...`)
- Tests: `cd python_server && pytest` (config in `python_server/pytest.ini`, async mode auto)
- Single test: `pytest tests/test_token_verification.py::test_name -v`
- API docs while running: `http://localhost:8000/docs`

### Database
- **`supabase/migrations/` is the single source of truth.** Apply every file in numeric order.
- `supabase/legacy/schema_pre_migrations.sql` is the pre-migrations schema the project was created from. Reference and test fixture only — never apply it. It drops every core table and refuses to run outside an `rr_it_*` test database.
- `0013_reconcile_schema.sql` converges either origin onto one schema and logs what it found to `schema_reconciliation_log`.
- Apply locally: `npx supabase migration up --local`, or loop `psql -h localhost -d <local db> -v ON_ERROR_STOP=1 -f` over `supabase/migrations/*.sql`. WARNING: `npx supabase db push` without `--local` changes the linked remote database and cannot be undone. Only the project owner runs it. See `docs/db/README.md`.
- Migrations are append-only and numerically ordered; create the next file rather than editing past ones.

## Architecture

### Two-tier split
- **Frontend** is a standalone Next.js 14 app under `frontend/` with its own `package.json`, `tsconfig.json`, and `node_modules`. It talks to the FastAPI backend over HTTP and to Supabase directly for auth + realtime + storage.
- **Backend** is a FastAPI app (`python_server/main.py`) that owns all business logic and DB writes. It validates Supabase JWTs (JWKS) on every protected request.

### Backend layering (`python_server/`)
- `main.py` — FastAPI app, CORS, lifespan-managed asyncpg pool, path normalization middleware, global exception handler that re-applies CORS headers on 500s, WebSocket endpoint at `/ws/session/{session_id}` (the client's first message must be `{"type":"auth","token":...}`).
- `routes.py` — all HTTP endpoints; thin handlers that delegate to service classes.
- `services.py` — `UserService`, `ChapterService`, `PNMService`, `VotingService`, `EventService`, `ExportService`, `NoteService`, `TagService`, `SessionService`, `UploadService`, `QuestionnaireService`, `InvitationService`. All DB access flows through these.
- `auth.py` — Supabase JWT verification via JWKS; `get_current_user` / `get_optional_user` dependencies.
- `database.py` — global asyncpg pool, `get_db` dependency.
- `websocket.py` — `ws_manager` broadcasts session events (`pnm_advance`, `lock_change`, `vote_cast`, `session_ended`) to subscribed clients.
- `rate_limit.py`, `cache.py`, `exceptions.py` — cross-cutting concerns wired in `main.py`.
- Routes are mounted under both `/api/v1` (canonical) and `/api` (backward compat) — keep this dual mount when adding routes.

### Frontend (`frontend/`)
- App Router. Authenticated app lives under `app/(dashboard)/` (admin, analytics, bid-list, compare, dashboard, events, exports, pipeline, pnms, profile, results, rush, settings, voting). Public/auth routes: `app/(marketing)`, `app/login`, `app/intake`, `app/interest`, `app/demo`.
- `lib/api.ts` — HTTP client; resolves base URL from `NEXT_PUBLIC_API_BASE_URL` (or legacy `NEXT_PUBLIC_API_URL`) and appends `/api` if missing. The JWT comes from the live Supabase session (`lib/auth.ts`). Chapter ID is cached in localStorage with 24h TTL.
- `lib/supabaseClient.ts` — direct Supabase client for auth.
- `hooks/useSessionWebSocket.ts` — websocket client for live voting sessions; derives the socket origin from the API base URL.
- `lib/queries.ts` — react-query hooks layered on top of `api.ts`.
- UI uses Subframe + Radix + Tailwind. `frontend/ui/` contains generated Subframe components.

### Data model
- Multi-tenant by `chapter_id`. Core tables: `users`, `chapters`, `memberships` (role: admin/exec/member), `pnms`, `voting_rounds`, `votes`, `pnm_notes`, `events`, `event_attendance`, plus session/questionnaire/tag/invitation tables added via migrations.
- Chapter isolation is enforced by the backend, which is the only thing that reads or writes tables. The frontend never queries a table through the Supabase client. `0019_enable_rls_public_tables.sql` and `0020_fix_memberships_policy_recursion.sql` (applied to production) enable row-level security on every table. `0021_rls_deny_all.sql` also revokes the public roles' grants so the anon key can read nothing; confirm it has been applied to production before relying on it.

### Live voting flow
Voting sessions are the performance-critical path: chair advances PNMs via the backend, which writes to `votes` and broadcasts over the websocket. Mobile swipe UI in `app/(dashboard)/voting/`. When changing voting logic, check both `VotingService`/`SessionService` and the websocket broadcast contract.

## Environment

- Root `.env` — backend: `DATABASE_URL`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_JWKS_URL`, `ALLOWED_ORIGINS` (CSV, no trailing slashes).
- `frontend/.env.local` — `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `NEXT_PUBLIC_API_BASE_URL`. Set `NEXT_PUBLIC_API_BASE_URL` with **no trailing slash and no `/api`**: `getApiBase()` appends `/api`, and `useSessionWebSocket` derives the socket origin by stripping it back off, so a trailing slash breaks both.
  - `NEXT_PUBLIC_WS_BASE_URL` is an optional override, only for deployments that terminate websockets on a different host than the API. Leave it unset otherwise.
  - There is no `NEXT_PUBLIC_SITE_URL`. Auth redirects are built from `window.location.origin` (`components/marketing/SignupWizard.tsx`, `app/login/page.tsx`), so the deployed domain must instead be allowlisted in **Supabase → Authentication → URL Configuration** (Site URL + Redirect URLs), or email verification and password reset will fail.
- `main.py` has its own minimal `.env` loader; it reads root `.env` and `backend/.env` without overriding existing env vars. When the file's `DATABASE_URL` is remote and `ALLOW_REMOTE_DB=1` is not set in the shell (setting it in the file does not count), the loader skips `DATABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY` and `SUPABASE_JWT_SECRET`.

## Deployment

Frontend → Vercel (root directory set to `frontend`). Backend → Render (`render.yaml` Blueprint, builds from `python_server/requirements.txt`). After deploy, update Render's `ALLOWED_ORIGINS` to include the Vercel domain. See `DEPLOYMENT.md`.

## Ship policy (default from the 2026-11-10 audit; Cole to edit)

This repository is public and production holds real chapter data, so the rules are stricter than the usual default.
- May do without asking: commit and push to a feature branch, open a PR. Merge an agent's own PR only for interface copy, styling and documentation changes, once the `backend` and `frontend` checks are green and the review is clean.
- Never merge without Cole, even with green checks: anything touching auth (`python_server/auth.py`, sign-in and signup pages), voting routes (backend voting, session and websocket code, `frontend/app/(dashboard)/voting/`), migrations, or row-level security. Open the PR and stop.
- Always stops for Cole: SQL against production, migrations applied anywhere but a throwaway local database, secrets and connection strings (never print, commit or move a value), production settings on Render, Vercel or Supabase, deleting branches. The existing rule stays: migrations are append-only, so add the next numbered file.
- Public repo: never commit `.audit/`, `CAPACITY_PLAYBOOK.md`, audit or security notes, real member data or any credential.
- Verified means: `https://rushrank.vercel.app` loads and the sign-in page is reachable, the backend `/health/db` answers 200 (allow about a minute for a cold start), and the PR's `backend` and `frontend` checks are green. A change to a screen is verified by opening that screen on the live site.
- Checks: `bash scripts/check.sh`.
- State file: `STATE.md` in the repository root. Read it first; run /handoff before ending substantial work.
