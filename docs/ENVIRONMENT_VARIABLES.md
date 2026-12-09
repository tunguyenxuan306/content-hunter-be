# Environment Variables

Names below are taken from application/deployment code. This document intentionally contains no secret values. `.env` was not inspected.

## Render backend

| Variable | Purpose |
|---|---|
| `ENVIRONMENT` | Use `production` on Render. |
| `DATABASE_URL` | PostgreSQL URL using the psycopg driver; SQLite is rejected. |
| `REDIS_URL` | Shared production Redis/Key Value endpoint for rate limiting and Celery. |
| `JWT_SECRET` | Unique signing secret, at least 32 characters in production. Do not rotate without a session impact plan. |
| `CORS_ORIGINS` | Comma-separated allowed origins. Include the exact Vercel origin if browser calls are direct. |
| `CREDENTIAL_ENCRYPTION_KEY` | Fernet key for stored Meta credentials. Preserve the existing key; changing it makes stored tokens unreadable. |
| `FRONTEND_BASE_URL` | `https://content-hunter-fe.vercel.app`. |
| `META_APP_ID` | Meta App ID. |
| `META_APP_SECRET` | Meta App Secret; backend only. |
| `META_REDIRECT_URI` | `https://content-hunter-fe.vercel.app/api/facebook/oauth/callback`; must match Meta configuration exactly. |
| `META_GRAPH_API_VERSION` | Graph API version, configured once in backend settings. |
| `META_PUBLISHING_ENABLED` | Keep false until an administrator approves production publishing. |
| `META_PUBLIC_PAGE_ACCESS_ENABLED` | Keep false unless the app has the required PPCA approval and verified endpoint capability. |
| `TIMEZONE` | Scheduler/system timezone. |
| `MEDIA_STORAGE_PATH`, `S3_ENDPOINT_URL`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET` | Media storage configuration; use a durable object store for multi-instance production. |

## Vercel frontend

| Variable | Purpose |
|---|---|
| `API_INTERNAL_URL` | Server-side rewrite destination, normally `https://content-hunter-be.onrender.com`. |
| `NEXT_PUBLIC_API_URL` | Optional browser API base used by ordinary API calls. OAuth start now bypasses it and uses the same-origin rewrite to preserve the state cookie. |

No AI provider key or AI provider configuration is currently consumed by the application source. Do not create a fake AI configuration; an AI module must be implemented before such a variable is useful.
