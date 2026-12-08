# Content Hunter API and background workers

FastAPI backend, SQLAlchemy models/migrations, private media service, and Celery worker/Beat tasks.

## Deploy on Render

Create or sync the Render Blueprint from `tunguyenxuan306/content-hunter-be` using `render.yaml`. Use the existing `content-hunter-be` service name and set its `DATABASE_URL` to the intended PostgreSQL database; the container applies Alembic migrations before starting. The Blueprint sets `ENVIRONMENT=production` and the production Vercel origin for CORS and OAuth redirects. Add a private S3-compatible bucket in the requested `S3_*` environment variables before relying on uploaded media, because Render's local container filesystem is temporary. Keep `META_PUBLISHING_ENABLED=false` until a real authorized Page is ready for a controlled test.

The API container applies Alembic migrations before starting. Verify `/api/health`, then confirm the migration and service logs in Render. Do not commit `.env`, database files, media, or credentials.

## Run locally

Use Python 3.12+, create a virtual environment, install `requirements.txt`, then run migrations and start Uvicorn:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

SQLite is suitable for local use. PostgreSQL and Redis are used for online background processing.
