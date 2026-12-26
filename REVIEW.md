# Review rules

- In this repo, failure looks like: one chapter seeing or changing another's
  data; a member doing something only a chair or officer may; a lost, doubled
  or wrong vote; phones in a live session showing different cards; a migration
  that fails on an empty database or damages existing rows; real people's data
  or a credential in this public repo.
- Every finding cites a file and line and a concrete way it fails.
- At most 3 nits. Skip lockfiles and `frontend/ui/` (generated).
- Flag every instance of a bug class, not only the first.
- Start with a count of findings. If there are none, say so.
- Check that each new or changed route looks up the caller's chapter and role
  on the server, is under both `/api/v1` and `/api`, and that a change to
  voting keeps the websocket events in step with the client.
- Do not describe an unfixed weakness in exploitable detail in a public PR
  comment or a committed file.
- Always escalate to Cole: auth, voting and websocket code, migrations,
  row-level security, data deletion, `.github/workflows/`,
  `.claude/settings.json`, `render.yaml` (`CLAUDE.md`, "Ship policy").
