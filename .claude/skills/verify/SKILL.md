---
name: verify
description: Verify a change to RushRank by running the whole app on a throwaway database with made-up people and trying to break it. Use before finishing any change to app behavior. Skip for docs-only changes.
---

Run from the repo root. Needs Node, the Postgres server binaries and
Chromium for Playwright.

1. Once per checkout: `bash scripts/check.sh backend` (builds `.venv-check`,
   runs unit and integration tests). Then, if a suite says Playwright's
   executable doesn't exist: `cd e2e && npx playwright install chromium`
   (a browser download; ask first if that needs permission).
2. Start the app and exercise the main flow, a live vote with a chair and
   four members:
   `.venv-check/bin/python scripts/local_stack.py -- node ws-voting.mjs 3 2`
   It creates the database, applies every migration, seeds made-up data,
   builds the frontend, runs the suite and removes it all. It passes when it
   ends `0 new blocker/high` and exits 0. Findings marked `(known)` are old
   defects, not yours. Allow several minutes: the build is the slow part.
3. Changed a screen or a role rule? Run these on the same stack:
   `... local_stack.py -- sh -c 'node roles.mjs && node visual.mjs'`
   Read the summary lines (`0 new`, `0 visual finding(s)`), then open the
   screenshots of the screens you touched in `e2e/screens/`, phone and
   laptop widths.
4. Changed something the suites don't reach? Run
   `.venv-check/bin/python scripts/local_stack.py` in the background; it
   stays up at `http://localhost:4370` (API `:4371`) until stopped. Signing in
   needs the session `e2e/lib/harness.mjs` injects, so drive it with a small
   Playwright script that uses `signIn()`. Stop it when done. Other suites
   are listed in `e2e/RUNBOOK.md`.
5. Try to break it: wrong role and signed out, another chapter's ids, the
   same action twice, a vote on a locked or ended session, the socket
   blocked, reload mid-session, empty and oversized input, a phone width.
6. Run `bash scripts/check.sh` (both halves) before a PR.
7. Report the exact commands, what you saw and what was not tested. If it did
   not start, say so with the error. Never report a pass you did not see.

Not covered here: real sign-in, sign-up and password reset, photo upload and
exports to storage, invitation email, the deployed site. Those need Supabase
or a live service.

Never as part of verifying: connect to the hosted Supabase project or any
deployed backend, run `supabase db push`, read a `.env` file, run `e2e/seed.py`
except through `e2e/guard.py`, send email, sign in as a real person, or put a
real person's name or data in a fixture, screenshot or PR.
