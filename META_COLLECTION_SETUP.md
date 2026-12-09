# Meta Page collection setup

## What this implementation does

- Uses the official Meta Graph API `/{page-id}/posts` endpoint only.
- Supports Pages managed by the connected account when a stored Page access token is available.
- Supports public Pages outside the connected account only after Meta approves Page Public Content Access (PPCA) for this app.
- Imports text, publication time, and the canonical post URL. It does not download third-party images/videos or republish them. A user must separately have rights to use media.
- Deduplicates collected posts by `(source_id, external_post_id)`.
- Runs manual scans through Celery and schedules due sources using each source's collection interval.

## Before scanning external public Pages

1. Submit the app for Meta's Page Public Content Access review and provide the requested use-case explanation, screencast, and test instructions.
2. Keep the app's OAuth permissions aligned with Meta's current requirements (including `pages_read_engagement` where required).
3. After Meta confirms approval, set this server-side environment variable:

   `META_PUBLIC_PAGE_ACCESS_ENABLED=true`

4. Restart the FastAPI server, Celery worker, and Celery Beat.
5. Create an external source with `Meta Graph API` access, enter the numeric Page ID in `ID nguồn bên ngoài`, and use the Page URL as the source URL.
6. Use **Quét ngay** and inspect the source's scan history. A successful job adds new text posts to the content library.

Do not set the flag before approval. OAuth scopes alone do not mean PPCA is approved. Never use browser scraping, session cookies, or automated logged-in browsing as a fallback.

## Local services

- FastAPI backend
- Redis
- Celery Worker
- Celery Beat

A scan request returns `QUEUED`; the worker changes it to `RUNNING`, then `COMPLETED`, `BLOCKED`, or `FAILED`. If the queue is unavailable, the API returns 503 and records a failed job.

## PostgreSQL schema

This implementation adds no database columns or tables. New collected posts use the existing PostgreSQL `posts` and `scan_jobs` tables. The retained historical SQLite file is not opened or changed by this feature.
