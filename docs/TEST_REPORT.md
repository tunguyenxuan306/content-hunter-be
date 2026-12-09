# Test and QA Report

**Date:** 2026-12-09 (Asia/Ho_Chi_Minh)

## Passed

- `frontend`: `npm.cmd test -- --reporter=dot` — 5 files, 15 tests passed, including same-origin OAuth start behavior.
- `frontend`: `npm.cmd run lint` — passed.
- `frontend`: `npm.cmd run build` — passed; Next.js production compile and TypeScript completed.
- `backend`: `.venv\Scripts\python.exe -m pytest -p no:cacheprovider unit_tests/test_oauth_redirect.py -q` — 7 passed.
- `backend`: `.venv\Scripts\python.exe -m compileall -q app tests unit_tests` — passed.

## Not run

- Database-backed tests in `backend/tests`. Their `conftest.py` drops and recreates the PostgreSQL `public` schema and requires both a database name ending in `_test` and explicit `CONTENT_HUNTER_ALLOW_TEST_DB_RESET=1`. No test database was configured for this run, and `.env` was not read.
- Real Meta OAuth, Page feed reads, and real publishing. No authorized test Page was used.
- Production health endpoints and production database/Redis/Worker state. The available online checker could not access the supplied production URLs.

The unrun items are not counted as passes. Source integration tests for successful Page matching, ID mismatch, and missing `pages_read_engagement` were added but await an isolated test PostgreSQL database.
