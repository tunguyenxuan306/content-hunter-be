from celery import Celery
from celery.signals import worker_process_init, worker_ready, worker_shutdown
from celery.schedules import crontab
from sqlalchemy import update
from ..core.config import settings
from ..db import engine
import threading, time, uuid
import logging
import os
from datetime import datetime, timezone, timedelta
from ..db import SessionLocal
from ..models import ScanJob
from ..services.background_runtime import heartbeat

_runtime_stop = threading.Event()
_runtime_thread = None
logger = logging.getLogger(__name__)

def mark_lease_less_legacy_jobs_for_review(db, *, cutoff):
    result = db.execute(update(ScanJob).where(
        ScanJob.status == "RUNNING",
        ScanJob.lease_expires_at.is_(None),
        ScanJob.started_at < cutoff,
    ).values(
        status="NEEDS_REVIEW",
        error_message="Legacy scan has no lease; confirm that its old worker stopped before retrying.",
    ).returning(ScanJob.id))
    return list(result.scalars())

celery_app = Celery(
    "content_hunter",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.workers.tasks"],
)
celery_app.conf.timezone = "Asia/Ho_Chi_Minh"
celery_app.conf.beat_schedule = {
    "publish-due-posts": {
        "task": "app.workers.tasks.publish_due_posts",
        "schedule": 30.0,
    },
    "auto-schedule-approved-posts": {
        "task": "app.workers.tasks.auto_schedule_approved",
        "schedule": 300.0,
    },
    "recover-stale-publish-claims": {
        "task": "app.workers.tasks.recover_stale_publish_claims",
        "schedule": 60.0,
    },
    "notify-upcoming-posts": {
        "task": "app.workers.tasks.notify_upcoming_posts",
        "schedule": 300.0,
    },
    "scan-authorized-sources": {
        "task": "app.workers.tasks.scan_authorized_sources",
        "schedule": crontab(minute="*/30"),
    },
}


@worker_process_init.connect
def dispose_inherited_database_pool(**_kwargs):
    """Ensure forked Celery workers open their own PostgreSQL connections."""
    engine.dispose(close=False)

def _worker_runtime(instance_id):
    from .tasks import scan_source_job
    while not _runtime_stop.wait(15):
        try:
            heartbeat("worker", instance_id)
            db = SessionLocal()
            try:
                now = datetime.now(timezone.utc)
                # Expired leases are safe to retry: scan collection is idempotent by source post ID.
                expired = db.query(ScanJob).filter(ScanJob.status == "RUNNING", ScanJob.lease_expires_at < now).all()
                for job in expired:
                    job.status = "QUEUED" if job.attempt_count < 3 else "FAILED"
                    job.error_message = "Worker lease expired; scan will be retried." if job.attempt_count < 3 else "Scan stopped after the retry limit."
                    job.next_retry_at = now + timedelta(seconds=min(30 * (2 ** max(0, job.attempt_count - 1)), 300)) if job.attempt_count < 3 else None
                    job.lease_token = None; job.lease_expires_at = None
                    if job.status == "FAILED": job.completed_at = now
                # A pre-lease worker may still be alive. Move old lease-less work
                # to an explicit review state, but never enqueue it automatically.
                legacy_cutoff = now - timedelta(minutes=10)
                legacy_ids = mark_lease_less_legacy_jobs_for_review(db, cutoff=legacy_cutoff)
                db.commit()
                if legacy_ids:
                    logger.warning("Moved %d lease-less legacy ScanJob(s) to NEEDS_REVIEW; none were enqueued", len(legacy_ids))
                due = db.query(ScanJob).filter(
                    ScanJob.status == "QUEUED",
                    (ScanJob.next_retry_at.is_(None) | (ScanJob.next_retry_at <= now)),
                    (ScanJob.last_enqueued_at.is_(None) | (ScanJob.last_enqueued_at < now - timedelta(seconds=30))),
                ).order_by(ScanJob.queued_at.asc()).limit(20).all()
                for job in due:
                    job.last_enqueued_at = now
                ids = [str(job.id) for job in due]
                db.commit()
            finally: db.close()
            for job_id in ids:
                try: scan_source_job.delay(job_id)
                except Exception: pass
        except Exception as exc:
            print(f"Worker heartbeat/recovery unavailable ({type(exc).__name__}); PostgreSQL jobs remain pending.", flush=True)

@worker_ready.connect
def start_worker_runtime(**_kwargs):
    global _runtime_thread
    _runtime_stop.clear(); instance = os.getenv("CONTENT_HUNTER_PROCESS_INSTANCE_ID", str(uuid.uuid4()))
    heartbeat("worker", instance)
    _runtime_thread = threading.Thread(target=_worker_runtime, args=(instance,), daemon=True)
    _runtime_thread.start()

@worker_shutdown.connect
def stop_worker_runtime(**_kwargs):
    _runtime_stop.set()
