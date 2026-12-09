# Changelog

## 2026-12-09

- Route Facebook OAuth start through the Vercel same-origin `/api` rewrite, so the OAuth state cookie and callback share the frontend origin even when `NEXT_PUBLIC_API_URL` targets Render.
- Link a Facebook Page source only after matching its configured/profile URL ID to a Page returned by Graph and verifying feed access with that Page's token.
- Persist source-level `pages_show_list` and `pages_read_engagement` results; leave unmatched or insufficiently authorized sources pending with a safe explanation.
- Add frontend OAuth proxy tests and backend integration assertions for verified Page matching and missing permission behavior.
- Record current product limitations and production verification blockers in the audit reports.
