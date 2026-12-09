# Feature Matrix

**Audit date:** 2026-12-10. Status reflects repository review and the locally available checks, not a production sign-off.

| Module | Status | Evidence and remaining work |
|---|---|---|
| Login and registration | PARTIAL | FastAPI authentication and JWT role lookup exist; registration and login are rate-limited. First production admin registration requires operator-configured `ADMIN_BOOTSTRAP_SECRET`. Phase 3 adds session-version JWT revocation through `POST /api/auth/logout-all`, admin account lock/unlock, and a user-scoped activity endpoint; migration is unexecuted. Password recovery is implemented in source but unavailable until SMTP is configured and its migration is verified; account deletion lifecycle remains blocked. |
| Dashboard and analytics | PARTIAL | Real owner-scoped summary counts, upcoming schedules, Meta-derived source analytics and engagement fields exist. Dashboard charts, per-Page publishing outcomes, automation health, activity feed and verified system-health panels are incomplete. |
| Facebook OAuth state and redirect | PASS (local tests) / BLOCKED (Meta production) | Random one-time state, DB hash/expiry, HttpOnly cookie, Vercel same-origin start proxy, and safe redirects are implemented. No live Meta account verification was possible. |
| Managed Facebook Pages | PASS (code path) / BLOCKED (live Meta) | `/me/permissions`, `/me/accounts`, encrypted user/Page tokens, ownership checks and capability checks exist. Real token revocation/App Review state has not been verified. |
| Facebook Page sources | PASS (verified callback path) / PARTIAL | A profile URL ID is linked only after a matching Graph API Page and successful Page-token feed read. Collection is bounded to one feed page (up to 100 items); pagination, metrics and richer media ingestion remain absent. |
| External Pages and PPCA | BLOCKED | External Page collection is guarded by a disabled-by-default flag and does not scrape. A full PPCA status model, capability registry, review workflow and admin UI are not implemented. |
| Source management | PASS (core CRUD) / PARTIAL | Create, update, disable, scan request and scan history APIs/UI exist. New user-created sources are owner-scoped; legacy unowned rows remain administrator-only. Rich job monitoring and user-owned Page OAuth are incomplete. |
| Content library and editor | PARTIAL | Manual import, edit/version handling, filtering, approvals, media association and an AI draft workflow exist. Rich preview, video composition, and complete draft lifecycle remain incomplete. |
| AI Content Hunter | PARTIAL (disabled by default) | Brand Profile API/UI and a server-side OpenAI rewrite adapter require explicit external-processing consent. AI key/model settings console, usage limits/budget reporting, retention controls and live provider verification remain outstanding. |
| Media | PARTIAL | Uploads record user attestation, rights basis and optional evidence; rights changes invalidate approval and queued schedules. Video publishing and independent evidence verification are not implemented. Legacy media may need rights reconfirmation. |
| Facebook publishing | PARTIAL / BLOCKED (real post) | Graph API text/photo publisher, confirmation workflow, scheduling records and retry/reconciliation code exist. Real publishing is disabled by default and has not been exercised on an authorized test Page. Video publishing is not implemented. |
| Meta App Review | BLOCKED (not submission-ready) | Permission use and reviewer/video draft are documented in `META_APP_REVIEW_READINESS.md`. No live scope grants, authorized test-Page publishing, public legal URLs, or deletion callback have been verified. No Meta approval is claimed. |
| Calendar and worker | PARTIAL | Celery worker/beat and scheduled collection/publishing tasks exist. Production worker/beat status, distributed deployment behavior and end-to-end scheduling were not reachable for verification. |
| Automation Center | PARTIAL / UNVERIFIED | Phase 4 adds a bilingual console, source scan/publishing history views, constrained retries, and a fail-closed global stop serialized with worker request admission. Its migrations are unexecuted; async AI job state, complete run audit, and production verification remain outstanding. |
| Users, teams and RBAC | PARTIAL / BLOCKED (full team administration) | User-created sources, posts and media are now owner-scoped; administrators can administer legacy rows. No complete role matrix, member management, or invitations. Phase 3 added admin lock/unlock and JWT revocation, but migrations and DB-backed checks remain outstanding. PostgreSQL-backed isolation integration tests have not run locally. |
| Notifications and audit | PARTIAL | In-app notifications and audit rows are present. Delivery channels, admin activity views, export/retention controls and complete event coverage need work. |
| Error monitoring | PARTIAL / BLOCKED (production) | Health checks and structured operation errors exist, but no verified external error tracker, metrics, alert routing, or production log-retention policy is configured. |
| Privacy, terms, support and data deletion | BLOCKED (Meta review) | No verified public Privacy Policy, Terms, support URL, account deletion flow, or signed Meta data-deletion callback exists. Do not submit until the operator supplies approved legal text and a tested deletion workflow. |
| System settings | FAIL | Facebook settings exist. AI, worker, storage, Redis, timezone and publishing governance do not have a complete settings console. |
| PostgreSQL migrations | PARTIAL / BLOCKED (database execution) | Linear chain has one head and migration history resolves. Legacy revisions use current metadata and `inspect()`; actual upgrade and database integration tests require an isolated `_test` PostgreSQL database, which was unavailable. No production DB was accessed. |
| Vercel/Render deployment | PARTIAL / BLOCKED | Build succeeded locally. Live health, production environment variable values, worker service and deployed commit could not be verified. |
| Security and reliability | PARTIAL | OAuth state and token encryption safeguards exist. This phase fixed editor access to the selected Page identity and tightened post/media owner consistency. PostgreSQL-backed isolation tests, full security testing, recovery/backup drill and production monitoring remain outstanding. |


## Phase 3 update

`TEST_DATABASE_URL` parses with a `_test` database name, but the target could not be reached read-only and reset acknowledgement is unset. No integration or migration execution occurred. Session, automation-control, and password-recovery migrations remain unverified against PostgreSQL. Backend compile, 35 unit tests, OpenAPI (55 paths), migration graph (one head), frontend tests (20), lint, TypeScript, and production build passed. Publishing flags remain false; no Meta call, real post, production access, or deletion was performed.


## Phase 4 update

Password recovery fails closed with 503 when SMTP is not configured; no email was sent. Data deletion remains unimplemented pending operator/legal retention policy and a verifiable deletion processor. Global emergency stop and the Automation Center are source-complete for the listed publishing and scan views but not migration- or production-verified. No live Meta API, post, production database, commit, push, or deploy was used.


## Phase 5 test classification

- Backend unit suite: PASS, 41 tests, pure/fake/mock only; no SQLite/PostgreSQL was used.
- PostgreSQL integration and migration execution: BLOCKED, target read-only connection failed and reset acknowledgement is unset.
- Frontend: PASS, 20 tests with mocked API, ESLint, TypeScript and production build.
- Emergency-stop Postgres concurrency, password-recovery database transactions, owner isolation and approval/image-rights invariants: NOT TESTED on PostgreSQL.
- Real Meta, SMTP, production environment: NOT TESTED; publishing flags remain false.
