# Product principles

Sources: `README.md`, `docs/rushrank-prd-v1.md`, `STATE.md`. "(assumed
2026-12-24)" marks a best guess where those do not answer. The PRD is the original plan and describes
some things that may not be built; where it and the README differ, the README
wins here.

- **Who it is for, and the one job:** a fraternity chapter running
  recruitment. The chair and officers run it, members vote, and recruits
  (PNMs) touch it only through a public form. The job: recruit profiles, event
  check-in and the chapter-wide vote in one place that works from every
  member's phone, instead of spreadsheets, paper ballots and group chats.
- **What a great session looks like:** the chair opens a session, everyone
  joins from a phone, each card changes for the whole room at once, votes are
  counted as they land, and the chair leaves with a ranked list. Nobody
  needs help joining and nobody has to ask whether their vote counted
  (assumed 2026-12-24).
- **Tradeoffs already made** (`README.md`, "Tradeoffs" and "Known
  limitations"):
  - Raw SQL over an ORM, for control; migrations are the guard against schema
    drift.
  - Authorization in the API rather than through row-level security, for one
    place to reason about access.
  - A single backend instance: sockets, cache and rate limits are in memory.
  - Votes are attributable; there is no secret ballot yet.
- **Non-goals:** PNM accounts, anything across chapters, scraping social media
  for profiles (`README.md`); payments, chat, an alumni portal, AI-made
  decisions (`docs/rushrank-prd-v1.md`).
- **Metrics and targets** (from the PRD, not known to be measured): intake
  under 60 seconds; vote state in sync across the room in under 300 ms (P95);
  no lost votes; ranked results in under 1 second for 500 PNMs. No lost votes
  and the room staying in step come first; the other numbers are goals, not
  release blockers (assumed 2026-12-24).
