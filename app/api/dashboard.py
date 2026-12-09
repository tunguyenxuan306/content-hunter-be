from datetime import datetime, time, timezone
from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session
from ..core.auth import get_current_user
from ..db import get_db
from ..models import Page, Post, ScheduledPost, Source
from ..services.access import scope_to_user

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/summary")
def summary(db: Session = Depends(get_db), user=Depends(get_current_user)):
    now = datetime.now(timezone.utc)
    midnight = datetime.combine(now.date(), time.min, tzinfo=timezone.utc)
    post_query = scope_to_user(db.query(Post), Post, user)
    status_counts = dict(
        post_query.with_entities(Post.status, func.count(Post.id))
        .filter(Post.deleted_at.is_(None))
        .group_by(Post.status)
        .all()
    )
    upcoming_query = db.query(ScheduledPost, Post, Source.name).join(
        Post, Post.id == ScheduledPost.post_id
    ).join(Source, Source.id == Post.source_id).filter(
        ScheduledPost.status == "QUEUED",
        ScheduledPost.scheduled_at >= now,
        Post.deleted_at.is_(None),
    )
    upcoming_query = scope_to_user(upcoming_query, ScheduledPost, user)
    upcoming_query = scope_to_user(upcoming_query, Post, user)
    upcoming = upcoming_query.order_by(ScheduledPost.scheduled_at.asc()).limit(5).all()
    page_query = db.query(Page.id).filter(Page.is_connected.is_(True))
    if user.role != "admin":
        page_query = page_query.filter(Page.owner_user_id == user.id)
    return {
        "collected_today": post_query.with_entities(func.count(Post.id)).filter(
            Post.collected_at >= midnight, Post.deleted_at.is_(None)
        ).scalar() or 0,
        "pending_review": status_counts.get("PENDING_REVIEW", 0),
        "editing": status_counts.get("EDITING", 0),
        "approved": status_counts.get("APPROVED", 0),
        "scheduled": status_counts.get("SCHEDULED", 0),
        "published": status_counts.get("PUBLISHED", 0),
        "failed": status_counts.get("FAILED", 0),
        "active_sources": scope_to_user(db.query(Source), Source, user).with_entities(func.count(Source.id)).filter(
            Source.enabled.is_(True), Source.status == "CONNECTED"
        ).scalar() or 0,
        "facebook_page_connected": page_query.first() is not None,
        "upcoming": [{
            "id": str(scheduled.id),
            "content": post.edited_content or post.original_content,
            "source_name": source_name,
            "scheduled_at": scheduled.scheduled_at,
        } for scheduled, post, source_name in upcoming],
    }
