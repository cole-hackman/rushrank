# Keep-warm Worker

A Cloudflare Worker that requests the backend's `/health/db` every 10 minutes.
The backend is on Render's free plan, which puts it to sleep after 15 minutes
without traffic, and the next visitor then waits for it to boot (21.6 s on
2026-12-26). It replaces the `Warm Backend` GitHub workflow, whose runs
arrived hours apart.

- **Deploy:** `npx wrangler@4.177.0 deploy` from this directory, after
  `npx wrangler@4.177.0 login` if you are signed out. Merging does not deploy it.
- **Check it:** Cloudflare dashboard, Workers, `rushrank-keep-warm`, Logs. A
  run fails when the backend does not answer 200 twice in a row. It sends no alert.
- **Turn it off:** `npx wrangler@4.177.0 delete` from this directory.
- **Test:** `npm test`.

Render allows 750 free hours a month for the whole workspace, and one service
kept awake uses up to 744. With a second free web service in the workspace, the
hours can run out, and Render then suspends all of them until the next month.
