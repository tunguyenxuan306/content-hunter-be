# Environment Variables

Names below are taken from application/deployment code and deployment manifests. This document intentionally contains no secret values. Local `.env` files remain ignored by Git; their values were checked without printing or connecting to the configured database.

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
| `EMAIL_SMTP_HOST`, `EMAIL_SMTP_PORT`, `EMAIL_SMTP_USERNAME`, `EMAIL_SMTP_PASSWORD`, `EMAIL_FROM_ADDRESS`, `EMAIL_SMTP_STARTTLS` | SMTP delivery for password recovery. The endpoint fails closed with 503 unless host, sender, and STARTTLS are configured. No SMTP credentials are configured in this workspace. |
| `META_APP_ID` | Meta App ID. |
| `META_APP_SECRET` | Meta App Secret; backend only. |
| `META_REDIRECT_URI` | `https://content-hunter-fe.vercel.app/api/facebook/oauth/callback`; must match Meta configuration exactly. |
| `META_GRAPH_API_VERSION` | Graph API version, configured once in backend settings. |
| `META_PUBLISHING_ENABLED` | Keep false until an administrator approves production publishing. |
| `META_PUBLIC_PAGE_ACCESS_ENABLED` | Keep false unless the app has the required PPCA approval and verified endpoint capability. |
| `TIMEZONE` | Scheduler/system timezone. |
| `MEDIA_STORAGE_PATH`, `S3_ENDPOINT_URL`, `S3_REGION`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET` | Media storage configuration; use a durable object store for multi-instance production. For S3-compatible providers, set the provider's endpoint and signing region. |

## Vercel frontend

| Variable | Purpose |
|---|---|
| `API_INTERNAL_URL` | Server-side rewrite destination, normally `https://content-hunter-be.onrender.com`. |
| `NEXT_PUBLIC_API_URL` | Optional browser API base used by ordinary API calls. OAuth start now bypasses it and uses the same-origin rewrite to preserve the state cookie. |

The settings model accepts `AI_CONTENT_ENABLED`, `OPENAI_API_KEY`, and `OPENAI_MODEL`, but the current source has no OpenAI provider call path. Keep the feature disabled and do not treat these settings as evidence that AI rewriting is operational.

`TEST_DATABASE_URL` belongs only in `backend/.env` and `backend/.env.example`. The local value is intentionally blank until an operator has created a dedicated disposable PostgreSQL database ending in `_test`; integration tests must not fall back to `DATABASE_URL`.
