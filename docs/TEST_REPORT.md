# Test and QA Report

**Date:** 2026-12-10 (Asia/Saigon)

## Verified locally

- Backend non-database unit tests: `python -m pytest -p no:cacheprovider unit_tests -q` — 19 passed. Includes OAuth, mocked Meta text/photo/multi-photo publishing, timeouts, token redaction, and PostgreSQL test-target safety checks.
- Backend source compile: `python -m compileall -q app scripts tests unit_tests` — passed.
- Frontend tests: `npm test -- --reporter=dot` — 5 files, 16 tests passed.
- Frontend lint: `npm run lint` — passed.
- Frontend TypeScript: `npx tsc --noEmit` — passed.
- Frontend production build: `npm run build` — passed.
- Favicon: ICO verified as 256×256 RGBA and production build completed successfully.
- Both Render manifests: YAML parsed and definitions match after normalizing their Docker contexts. Worker/Beat command, required env keys, unique keys, and both default-off flags were checked.
- The listed Celery Beat shelf files are ignored by Git and excluded by source ZIP packaging; they are untracked runtime artifacts.

## GitHub Actions

- Backend workflow: `.github/workflows/backend-postgres-tests.yml` runs from the backend repository root, uses an ephemeral PostgreSQL 16 `content_hunter_test` database, checks that `DATABASE_URL` is absent, and runs `tests` plus `unit_tests`. A healthy PostgreSQL service is required before the job starts; Alembic migration errors fail pytest collection.
- Frontend workflow: `frontend/.github/workflows/frontend-ci.yml` runs `npm ci`, lint, TypeScript, unit tests, and production build from the frontend repository root.

Added `.github/workflows/backend-postgres-tests.yml` at the backend repository root. It provisions an ephemeral PostgreSQL 16 service with a `content_hunter_test` database, sets `TEST_DATABASE_URL` and the explicit disposable-database confirmation, verifies `DATABASE_URL` is absent, then runs both `tests` and `unit_tests`. Neither workflow has run on GitHub from this environment.

## Not verified in this environment

- Dependency advisory lookup: `npm audit` could not reach the npm registry; `pip-audit` is not installed. Dependency vulnerability status is therefore unknown.

- Full database-backed backend tests: local port 5432 is closed; no PostgreSQL service/client is installed, and Docker Engine is unavailable. No local test database was created. The suite was not pointed at the configured application database or production.
- Production Render environment, PostgreSQL, Redis, Worker/Beat health, Meta OAuth credentials, Page permission grants, or production network behavior.
- Real Meta publishing/readback. No real Meta request or post was made; publishing and external Page collection remain disabled.

Unrun checks are not counted as passes. The test fixture resets only the selected test database's `public` schema, requires a database name ending in `_test` plus `CONTENT_HUNTER_ALLOW_TEST_DB_RESET=1`, and now fails closed if the configured application database has the same database name even when hostname aliases differ.
