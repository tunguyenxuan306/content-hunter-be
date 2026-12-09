# Database and Migration Audit — 2026-12-10

**Result: migration graph is linear and resolves to one head; database execution is blocked locally.** No database was connected, inspected, changed, or reset during this audit.

## Chain review

| Revision | Parent | Purpose | Migration characteristics / rollback risk |
|---|---|---|---|
| `20251206_initial` | base | Initial tables | Uses current `Base.metadata.create_all` for a fixed table list. It is not a frozen historical schema; later model edits can change fresh-install behavior. Downgrade drops the core tables and data. |
| `20261206_phase2` | initial | Content workflow columns and source tables | Calls `create_all` for selected tables, then `inspect()` to add missing columns/indexes. Offline mode cannot execute `inspect()`. Downgrade removes columns/tables and data. |
| `20261206_source_status` | phase2 | Normalize status values | Online SQL update. Downgrade lowercases known statuses; no rows are deleted. |
| `20261207_phase3_pub` | source status | OAuth/publishing fields and tables | Uses `inspect()`, current model metadata, and row updates. It disconnects legacy Pages, fills attempt IDs, and moves duplicate active slots to reconciliation. Downgrade drops fields/tables and is not a lossless rollback. |
| `20261209_facebook_post_metrics` | phase3 | Collection cursor and metrics | Uses `inspect()` and adds nullable fields/index. Downgrade drops the collected metrics/cursor data. |
| `20261210_brand_ownership` | metrics | Owner IDs, image-rights data, approval snapshots, Brand Profiles | Adds nullable owner/rights fields without assigning legacy ownership, replaces global media-hash uniqueness with per-owner uniqueness, and creates a profile table. Downgrade raises intentionally to prevent automatic loss of new data. |
| `20261210_account_sessions` | brand ownership | Session revocation | Adds `users.session_version` with a server default of zero. Additive change; migration execution has not been verified against PostgreSQL. |
| `20261210_automation_control` | account sessions | Emergency stop | Adds the fail-closed publishing-control singleton and `publish_logs.request_started_at`. Seeds stop enabled. Downgrade intentionally refuses. |
| `20261210_password_recovery` | automation control | Password recovery | Adds hashed, single-use reset-token records with expiry. Downgrade intentionally refuses. |

At the initial migration audit, `alembic history --verbose` and `alembic heads` showed `20261210_brand_ownership` as the head. Phase 4 adds two linear revisions; the current source head is `20261210_password_recovery`. Full offline SQL generation stops in `20261206_phase2` because `inspect(MockConnection)` is unsupported; later revisions also inspect the live database. Migration ordering is a single linear chain.

## Legacy ownership and safety

The new migration leaves existing `sources`, `posts`, and `media_assets` owner IDs `NULL`. The access layer exposes these legacy rows to administrators and hides them from editors. It does not infer ownership from source/Page IDs or copy data. An operator must review and assign ownership through a future reviewed process if editors need legacy access.

No production rollback should use `alembic downgrade`. Revisions before the new forward-only revision can drop persisted fields/tables or modify Page/publishing state. Back up PostgreSQL and private media, test an upgrade on a disposable clone, then use a new forward migration to correct a failed change. A database restore is the rollback path only after its consistency and recovery point are verified.

## Local PostgreSQL test database (instructions only; not executed)

Use a local/disposable PostgreSQL instance, never the production host or production credentials. Choose a dedicated database name such as `content_hunter_phase2_test`.

1. Connect with a local PostgreSQL administrator to the intended **test cluster** and create the empty database:

   ```sql
   CREATE DATABASE content_hunter_phase2_test;
   ```

2. In a PowerShell session from `backend`, point only `TEST_DATABASE_URL` to that database and set the explicit reset acknowledgement. Use a local test role/password; do not copy production connection details:

   ```powershell
   $env:TEST_DATABASE_URL = "postgresql+psycopg://test_user:LOCAL_TEST_PASSWORD@localhost:5432/content_hunter_phase2_test"
   $env:CONTENT_HUNTER_ALLOW_TEST_DB_RESET = "1"
   .\.venv\Scripts\python.exe -m pytest -q
   ```

3. The shared integration fixture validates `TEST_DATABASE_URL` ends in `_test`, requires the acknowledgement, refuses a database name matching the `DATABASE_URL` from `.env`, and only then drops/recreates the test database's `public` schema and upgrades migrations. Verify the test host is local/disposable and the database name is `_test` before setting the acknowledgement. Do not run Alembic directly for this resettable test flow: `migrations/env.py` reads `DATABASE_URL` and does not apply the test fixture's safety guard.

The GitHub Actions workflow provisions its own PostgreSQL 16 `content_hunter_test` service and is separate from local/production databases.

## Current verification limits

- At the initial audit, `TEST_DATABASE_URL` was configured but its name did not end in `_test`; the value was not printed or used. Reset acknowledgement was unset.
- No PostgreSQL client or Docker daemon is available in this environment.
- Backend integration tests and migration execution were therefore not run.
- No production database was connected, inspected, migrated, or reset.


## Phase 3 database gate recheck

At the Phase 3 check, `TEST_DATABASE_URL` was absent/blank and the reset acknowledgement was unset. Per that phase?s safety gate, no migration, integration fixture, or schema-changing command was run. Do not substitute `DATABASE_URL`; the safety fixture is the only approved integration-test entry point because it validates the `_test` suffix, reset acknowledgement, and separation from the configured app URL before resetting the disposable schema. The new session-version migration is therefore source-reviewed only.


## Phase 4 database gate

The latest local check parses `TEST_DATABASE_URL` as PostgreSQL with a database name ending in `_test`, but a read-only connection attempt failed before the server identity could be verified. `CONTENT_HUNTER_ALLOW_TEST_DB_RESET` is not set to `1`. No migration or schema reset was run. The newest source migrations (`20261210_account_sessions`, `20261210_automation_control`, `20261210_password_recovery`) have only been checked as a linear Alembic history, not executed or integration-tested. Do not replace the test URL with `DATABASE_URL`.


## Phase 5 verification result

- Static history check: one linear chain, current head `20261210_password_recovery`. The Phase 1?4 revisions were reviewed for ordering and downgrade hazards; no historical migration was edited.
- `TEST_DATABASE_URL` parser check passed PostgreSQL scheme, `_test` database suffix, and distinct host/database comparisons against the parsed app URL. A read-only server identity query could not connect. No URI/host/credentials were printed.
- `CONTENT_HUNTER_ALLOW_TEST_DB_RESET` is not enabled. The integration fixture drops and recreates the `public` schema, so neither integration tests nor migrations were run. No production URL was used to connect.
- Fixed `tests/conftest.py` to load `TEST_DATABASE_URL` from backend `.env` only when no process value exists. It still requires explicit process reset acknowledgement and validates target before schema reset. Unit tests cover dotenv precedence, `_test`, host separation, app-database separation and missing acknowledgement.
- Schema after migration, migration execution, legacy row ownership, session persistence, and concurrent emergency-stop behavior remain BLOCKED until an operator provides a reachable disposable test target and separately authorizes schema reset. No downgrade was attempted.
