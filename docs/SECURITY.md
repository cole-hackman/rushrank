# Threat model

Sources: `python_server/auth.py`, `python_server/routes.py`,
`python_server/rate_limit.py`, `supabase/migrations/`, `README.md`,
`CLAUDE.md`, `STATE.md`. "(assumed 2026-12-24)" marks a best guess where those
do not answer.

This states what the app is meant to guarantee. It is not an audit and not a
claim that the code meets every line today. This repository is public: do not
add descriptions of unfixed weaknesses here.

- **Data we hold, and how sensitive:**
  - About recruits: name, email, phone, hometown, major, year, photo, grades
    where a chapter uses them, attendance, tags, notes, votes and bid outcome.
    Personal, and the opinions about a person are the most sensitive part.
  - About members: name, email, role, how they voted, what they wrote. Notes
    can be marked anonymous; the author is still stored.
  - Secrets: the database connection string and the Supabase service role key
    (server only). Error reports go to Sentry only when a DSN is set.
- **Trust boundaries:**
  - The browser is untrusted. The Supabase anon key in it is public by design.
  - The API is where access has to be decided: verify the Supabase JWT, then
    the caller's chapter and role. It talks to Postgres directly, so do not
    rely on row-level security to restrict it.
  - Row-level security (migrations `0019`, `0020`) is there for direct access
    with the public key.
  - Public routes under `/public/` take input with no sign-in.
  - Third parties: Supabase (database, auth, storage), Vercel, Render,
    MailerLite for invitations, Sentry.
- **Realistic attackers and what they want:**
  - A recruit, or a friend of one, who wants to read notes or votes, or to
    change the outcome.
  - A member who wants to see or do more than their role allows.
  - A user of one chapter reaching another chapter's data.
  - Anyone on the internet abusing public forms or sign-in.
- **Must always hold:**
  - No request reads or changes another chapter's data, or another chapter's
    accounts.
  - Chair and officer actions are checked for role on the server, not only
    hidden in the interface.
  - A locked or ended session accepts no votes.
  - An anonymous note does not reveal its author to other members.
  - Live updates reach only people allowed to see that session.
  - The read-only demo account cannot write.
  - No credential and no real person's data is committed (the repo is public).
- **Accepted risks / out of scope, and why:**
  - Votes are attributable to the voter (`README.md`).
  - One backend instance, so a deploy drops live connections (`README.md`).
  - Nothing else is accepted by default (assumed 2026-12-24).
  - Recruit data is kept while the chapter uses the app, with no automatic
    expiry. A recruit may ask for their data to be deleted, and a chapter
    admin handles the request (assumed 2026-12-24).
- **Changes that always need Cole:** auth and sign-in pages, voting, session
  and websocket code, migrations and row-level security, anything that runs
  SQL on production, production settings, secrets (`CLAUDE.md`, "Ship
  policy").
