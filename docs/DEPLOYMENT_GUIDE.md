# Deployment Guide — Current Vercel/Render Layout

This guide reflects repository configuration and the URLs supplied for the project. A production deployment or health check was not verified in this session.

## Frontend — Vercel

- Repository: `content-hunter-fe`.
- Project root: repository root (the source workspace folder is `frontend/`).
- Build: `npm run build`.
- Production site: `https://content-hunter-fe.vercel.app`.
- Set `API_INTERNAL_URL=https://content-hunter-be.onrender.com` for the Next.js `/api/:path*` rewrite. Keep the callback on the Vercel origin.
- The Facebook OAuth start action is explicitly forced through `/api/facebook/oauth/start`; the registered callback is `/api/facebook/oauth/callback` on this origin.

## Backend — Render

- Repository: `content-hunter-be`.
- Project root: repository root (the source workspace folder is `backend/`).
- Build dependencies from `requirements.txt`.
- Run migrations as a pre-deploy command: `alembic upgrade head`.
- Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`.
- Health endpoint: `/api/health`; it checks PostgreSQL and, in production, Redis reachability.
- Set `FRONTEND_BASE_URL=https://content-hunter-fe.vercel.app` and exact `META_REDIRECT_URI=https://content-hunter-fe.vercel.app/api/facebook/oauth/callback`.
- The web service runs Alembic before Uvicorn. The separate Celery Worker and Beat services start through `python -m scripts.run_worker worker` and `python -m scripts.run_worker beat`; each waits up to five minutes for PostgreSQL's `alembic_version` to reach the current Alembic head before starting Celery.
- Worker and Beat reference the web service's `DATABASE_URL`, `JWT_SECRET`, `CREDENTIAL_ENCRYPTION_KEY`, Meta app credentials, Graph API version, frontend URL, and S3 settings, plus the Redis Key Value connection string. Secret values are service references, not literals in either manifest. `META_PUBLISHING_ENABLED` and `META_PUBLIC_PAGE_ACCESS_ENABLED` are explicitly false on all services.
- The GitHub Actions workflow `.github/workflows/backend-postgres-tests.yml` runs all backend tests against its own ephemeral `content_hunter_test` PostgreSQL 16 service. It does not configure `DATABASE_URL`; the test guard also refuses matching app/test database names, including host aliases.
- Worker/Beat production health and the Render manifest deployment were not checked. No production service was changed in this review.

For an empty production database, set a high-entropy `ADMIN_BOOTSTRAP_SECRET` in the backend's private environment before the first administrator signs up. Enter that one-time code in the registration form over HTTPS, then remove the secret from the service environment after the admin account exists. If the database is empty and the secret is absent or incorrect, production registration fails closed; later registrations receive only the editor role. Do not put the code in a URL, source file, screenshot, or shared log.

## Release checks

1. Confirm Vercel rewrite points to the current Render backend.
2. Confirm Render uses PostgreSQL and Redis, then inspect `/api/health` from an authorized operator environment.
3. Confirm the Meta app's registered callback exactly matches `META_REDIRECT_URI`.
4. Verify OAuth with a Meta test user/Page and inspect actual granted scopes and Page-token feed read.
5. Keep `META_PUBLISHING_ENABLED=false` until an admin authorizes a controlled test Page publishing run.
6. Do not change signing/encryption secrets or run migrations against production without a verified backup and explicit release plan.
