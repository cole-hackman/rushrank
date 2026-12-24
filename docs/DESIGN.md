# Design principles

Sources: `frontend/app/globals.css`, `frontend/tailwind.config.ts`,
`frontend/app/layout.tsx`, `frontend/components/`, `README.md`. Screens were
looked at in local screenshots from `e2e/visual.mjs` (light theme only).
`TODO(Cole)` marks what those do not answer.

- **Feel:** a phone tool used in a crowded, dim room. Cream page, white cards,
  near-black text, large rounded controls. TODO(Cole): reference products.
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
  (`lib/api.ts`). TODO(Cole): what every screen must show while loading, empty,
  failed or offline.
- **Mobile and accessibility:** every screen has to work at phone width, with the
  bottom navigation (`BottomNav.tsx`). Pinch zoom stays enabled. Use the
  `touch:` variant to give controls a 44px target on touch screens.
  TODO(Cole): contrast and screen reader minimums.
- **Never do:** disable zoom; hide an action on phones that a role needs.
  TODO(Cole): the rest.
