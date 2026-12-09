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
- Run the Celery worker and Beat as separate Render services using the same database/Redis configuration. Their live status was not checked.

## Release checks

1. Confirm Vercel rewrite points to the current Render backend.
2. Confirm Render uses PostgreSQL and Redis, then inspect `/api/health` from an authorized operator environment.
3. Confirm the Meta app's registered callback exactly matches `META_REDIRECT_URI`.
4. Verify OAuth with a Meta test user/Page and inspect actual granted scopes and Page-token feed read.
5. Keep `META_PUBLISHING_ENABLED=false` until an admin authorizes a controlled test Page publishing run.
6. Do not change signing/encryption secrets or run migrations against production without a verified backup and explicit release plan.
