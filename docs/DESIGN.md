# Design principles

Sources: `frontend/app/globals.css`, `frontend/tailwind.config.ts`,
`frontend/app/layout.tsx`, `frontend/components/`, `README.md`. Screens were
looked at in local screenshots from `e2e/visual.mjs` (light theme only).
"(assumed 2026-12-24)" marks a best guess where those
do not answer.

- **Feel:** a phone tool used in a crowded, dim room. Cream page, white cards,
  near-black text, large rounded controls. No
  outside reference product; match the existing screens (assumed 2026-12-24).
- **Color:** use the tokens in `globals.css` (`--bg`, `--surface`, `--fg`,
  `--accent-hex` and the shadcn HSL set), not literal colors. A chapter's
  accent color replaces the default at runtime (`ChapterThemeProvider.tsx`).
  A dark theme is defined under `.dark`.
- **Type:** Work Sans for the interface and Instrument Serif for marketing
  headings, loaded with `next/font` (`app/layout.tsx`). Refer to them through
  `font-sans` and `font-serif` (the `--font-sans` and `--font-serif`
  variables), not by family name: a literal `"Work Sans"` does not match the
  self-hosted font.
- **Components:** Radix and shadcn-style pieces in `components/ui/`, generated
  Subframe components in `frontend/ui/`.
- **Required states:** destructive actions ask through the in-app dialog
  (`ConfirmProvider.tsx`), not `window.confirm`; messages go through
  `ToastProvider.tsx`; a slow backend shows that it is waking up
  (`lib/api.ts`). Every screen shows that it is loading; says what is empty and
  what to do next; says what failed and offers a retry; and, offline, never
  shows a change as saved before the server confirms it (assumed 2026-12-24).
- **Mobile and accessibility:** every screen has to work at phone width, with the
  bottom navigation (`BottomNav.tsx`). Pinch zoom stays enabled. Use the
  `touch:` variant to give controls a 44px target on touch screens.
  Text meets WCAG AA contrast, every control has an accessible name, voting
  works from a keyboard and motion respects the reduced-motion setting
  (assumed 2026-12-24).
- **Never do:** disable zoom; hide an action on phones that a role needs.
  Name a font family directly instead of using `font-sans` or `font-serif`;
  use color alone to carry meaning (assumed 2026-12-24).
