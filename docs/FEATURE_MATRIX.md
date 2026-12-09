# Feature Matrix

**Audit date:** 2026-12-09. Status reflects repository review and the tests listed in [TEST_REPORT.md](TEST_REPORT.md), not a production sign-off.

| Module | Status | Evidence and remaining work |
|---|---|---|
| Login and registration | PASS (local code path) | FastAPI auth endpoints and client authentication flows exist. Password recovery, refresh tokens, session inventory/revocation, and a complete account lifecycle are not implemented. |
| Dashboard | FAIL | Summary uses stored counts, but the requested per-Page analytics, charts, activity feed, AI and system health panels are not present. |
| Facebook OAuth state and redirect | PASS (local tests) / BLOCKED (Meta production) | Random one-time state, DB hash/expiry, HttpOnly cookie, Vercel same-origin start proxy, and safe redirects are implemented. No live Meta account verification was possible. |
| Managed Facebook Pages | PASS (code path) / BLOCKED (live Meta) | `/me/permissions`, `/me/accounts`, encrypted user/Page tokens, ownership checks and capability checks exist. Real token revocation/App Review state has not been verified. |
| Facebook Page sources | PASS (verified callback path) / PARTIAL | A profile URL ID is linked only after a matching Graph API Page and successful Page-token feed read. Collection is bounded to one feed page (up to 100 items); pagination, metrics and richer media ingestion remain absent. |
| External Pages and PPCA | BLOCKED | External Page collection is guarded by a disabled-by-default flag and does not scrape. A full PPCA status model, capability registry, review workflow and admin UI are not implemented. |
| Source management | PASS (core CRUD) / PARTIAL | Create, update, disable, scan request and scan history APIs/UI exist. Source ownership/tenant separation and richer job monitoring need work. |
| Content library and editor | PARTIAL | Manual import, edit/version handling, filtering, approvals and media association exist. No AI writing, rich preview, video composition or complete draft lifecycle. |
| AI Content Hunter | FAIL | No AI provider integration, key management, model settings, usage history or generation API/UI found. |
| Media | PARTIAL | User uploads, storage adapters, permission notes and image editor exist. Video upload/processing/publishing and deeper file-security verification are incomplete. |
| Facebook publishing | PARTIAL / BLOCKED (real post) | Graph API text/photo publisher, confirmation workflow, scheduling records and retry/reconciliation code exist. Real publishing is disabled by default and has not been exercised on an authorized test Page. Video publishing is not implemented. |
| Calendar and worker | PARTIAL | Celery worker/beat and scheduled collection/publishing tasks exist. Production worker/beat status, distributed deployment behavior and end-to-end scheduling were not reachable for verification. |
| Users, teams and RBAC | FAIL | Current code effectively uses `admin` and `editor`; no complete Super Admin/Manager/Viewer matrix, member management, invitations, lockout or session controls. Tenant isolation is not comprehensive. |
| Notifications and audit | PARTIAL | In-app notifications and audit rows are present. Delivery channels, admin activity views and complete event coverage need work. |
| System settings | FAIL | Facebook settings exist. AI, worker, storage, Redis, timezone and publishing governance do not have a complete settings console. |
| PostgreSQL migrations | PASS (configuration) / BLOCKED (production data) | Runtime rejects SQLite and migrations are present. Production DB connectivity, backup, migration state and data integrity were not inspected or changed. |
| Vercel/Render deployment | PARTIAL / BLOCKED | Build succeeded locally. Live health, production environment variable values, worker service and deployed commit could not be verified. |
| Security and reliability | PARTIAL | OAuth state and token encryption safeguards exist. Full security testing, multi-tenant authorization audit, recovery/backup drill and production monitoring remain outstanding. |
