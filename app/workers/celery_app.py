from celery import Celery
from celery.signals import worker_process_init
from celery.schedules import crontab
from ..core.config import settings
from ..db import engine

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
