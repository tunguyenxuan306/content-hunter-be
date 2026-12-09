from datetime import datetime, timedelta, timezone
from collections import Counter
import re
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, update
from sqlalchemy.orm import Session
from ..core.auth import get_current_user
from ..db import get_db
from ..models import Approval, MediaAsset, Post, Source, User
from ..schemas import ApprovalDecision, BulkPostAction, PostCreate, PostEdit

router = APIRouter(prefix="/api/posts", tags=["content"])
approval_router = APIRouter(prefix="/api/approvals", tags=["approvals"])

_WORD = re.compile(r"[\wÀ-ỹ]+", re.UNICODE)
_HASHTAG = re.compile(r"(?<!\w)#([\wÀ-ỹ]+)", re.UNICODE)
_STOP_WORDS = {
    "và", "là", "của", "cho", "các", "những", "một", "này", "đó", "với", "trong", "được",
    "khi", "từ", "đến", "đang", "có", "không", "the", "and", "for", "with", "this", "that",
    "from", "your", "you", "our", "are", "was", "have", "has", "but", "not", "get", "new",
}


def serialize_post(post: Post, source_name: str, db: Session) -> dict:
    asset_ids = [UUID(str(item)) for item in (post.media_asset_ids or [])]
    assets = db.query(MediaAsset).filter(
        MediaAsset.id.in_(asset_ids), MediaAsset.is_deleted.is_(False)
    ).order_by(MediaAsset.position.asc()).all() if asset_ids else []
    return {
        "id": post.id,
        "source_id": post.source_id,
        "source_name": source_name,
        "external_post_id": post.external_post_id,
        "original_content": post.original_content,
        "edited_content": post.edited_content,
        "source_url": post.source_url,
        "original_publication_date": post.original_publication_date,
        "collected_at": post.collected_at,
        "status": post.status,
        "media_asset_ids": [str(item) for item in (post.media_asset_ids or [])],
        "hashtags": post.hashtags or [],
        "facebook_metrics": post.facebook_metrics,
        "edit_version": post.edit_version,
        "media": [{
            "id": str(asset.id),
            "file_name": asset.file_name,
            "mime_type": asset.mime_type,
            "width": asset.width,
            "height": asset.height,
            "position": asset.position,
            "permission_status": asset.permission_status,
            "thumbnail_url": f"/api/media/{asset.id}/thumbnail",
            "file_url": f"/api/media/{asset.id}/file",
        } for asset in assets],
    }


@router.get("")
def list_posts(
    search: str | None = None,
    source_id: UUID | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    keyword: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    sort: str = Query(default="desc", pattern="^(asc|desc)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    include_deleted: bool = False,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    query = db.query(Post, Source.name).join(Source, Source.id == Post.source_id)
    if not include_deleted:
        query = query.filter(Post.deleted_at.is_(None))
    if source_id:
        query = query.filter(Post.source_id == source_id)
    if status_filter:
        query = query.filter(Post.status == status_filter.upper())
    if date_from:
        query = query.filter(Post.collected_at >= date_from)
    if date_to:
        query = query.filter(Post.collected_at <= date_to)
    if search:
        term = f"%{search.strip()}%"
        query = query.filter(or_(
            Post.original_content.ilike(term),
            Post.edited_content.ilike(term),
            Post.external_post_id.ilike(term),
            Source.name.ilike(term),
        ))
    if keyword:
        term = f"%{keyword.strip().lstrip('#')}%"
        query = query.filter(or_(
            Post.original_content.ilike(term),
            Post.edited_content.ilike(term),
            func.cast(Post.hashtags, str).ilike(term),
        ))
    total = query.count()
    ordering = Post.collected_at.asc() if sort == "asc" else Post.collected_at.desc()
    rows = query.order_by(ordering).offset((page - 1) * page_size).limit(page_size).all()
    return {
        "items": [serialize_post(post, name, db) for post, name in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
    }


@router.get("/analytics")
def post_analytics(
    days: int = Query(default=30, ge=7, le=365),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    """Summarize posts collected from Meta Graph API; imported/manual records are excluded."""
    now = datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    rows = db.query(Post, Source.name).join(Source, Source.id == Post.source_id).filter(
        Source.access_method == "meta_graph_api",
        Source.source_type.in_(["facebook_page", "external"]),
        Post.deleted_at.is_(None),
        Post.original_publication_date >= since,
    ).all()
    daily: Counter[str] = Counter()
    source_counts: Counter[tuple[str, str]] = Counter()
    words: Counter[str] = Counter()
    hashtags: Counter[str] = Counter()
    topics: Counter[str] = Counter()
    metric_rows: list[dict] = []

    for post, source_name in rows:
        published_at = post.original_publication_date
        if published_at.tzinfo is None:
            published_at = published_at.replace(tzinfo=timezone.utc)
        day = published_at.date().isoformat()
        daily[day] += 1
        source_counts[(str(post.source_id), source_name)] += 1
        content = post.original_content or ""
        tokens = [token.casefold() for token in _WORD.findall(content) if len(token) > 2 and token.casefold() not in _STOP_WORDS]
        words.update(tokens)
        hashtags.update(tag.casefold() for tag in _HASHTAG.findall(content))
        topics.update(f"{left} {right}" for left, right in zip(tokens, tokens[1:]) if left != right)
        if isinstance(post.facebook_metrics, dict):
            metric_rows.append(post.facebook_metrics)

    def top(counter: Counter[str], limit: int = 10) -> list[dict]:
        return [{"term": term, "count": count} for term, count in counter.most_common(limit)]

    metric_keys = ("shares", "comments", "reactions")
    totals = {key: sum(row.get(key, 0) for row in metric_rows if isinstance(row.get(key), int)) for key in metric_keys}
    averages = {
        key: round(totals[key] / len(metric_rows), 2) if metric_rows else None
        for key in metric_keys
    }
    return {
        "period_days": days,
        "source": "meta_graph_api",
        "posts": len(rows),
        "daily_frequency": [
            {"date": (since.date() + timedelta(days=offset)).isoformat(), "count": daily.get((since.date() + timedelta(days=offset)).isoformat(), 0)}
            for offset in range(days)
        ],
        "sources": [
            {"source_id": source_id, "source_name": source_name, "posts": count, "posts_per_day": round(count / days, 2)}
            for (source_id, source_name), count in source_counts.most_common()
        ],
        "keywords": top(words),
        "hashtags": top(hashtags),
        "topics": top(topics),
        "engagement": {
            "posts_with_metrics": len(metric_rows),
            "totals": totals if metric_rows else None,
            "averages_per_measured_post": averages,
            "basis": "Meta Graph API engagement fields only; no reach or impression estimate.",
        },
    }


@router.post("", status_code=status.HTTP_201_CREATED)
def create_post(payload: PostCreate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    source = db.get(Source, payload.source_id)
    if not source or not source.enabled:
        raise HTTPException(404, "Enabled source not found")
    if source.status in {"UNSUPPORTED", "DISCONNECTED", "ERROR"}:
        raise HTTPException(409, f"Source cannot accept content in state {source.status}")
    existing = db.query(Post).filter_by(source_id=payload.source_id, external_post_id=payload.external_post_id).first()
    if existing:
        raise HTTPException(409, "Duplicate source post")
    if len({str(item) for item in payload.media_asset_ids}) != len(payload.media_asset_ids):
        raise HTTPException(422, "Duplicate media identifiers are not allowed")
    assets = []
    for asset_id in payload.media_asset_ids:
        asset = db.get(MediaAsset, asset_id)
        if not asset or asset.is_deleted or asset.permission_status != "PERMITTED":
            raise HTTPException(422, "Each selected media file must exist and be permitted for use")
        assets.append(asset)
    post = Post(
        source_id=payload.source_id,
        external_post_id=payload.external_post_id,
        original_content=payload.original_content,
        source_url=str(payload.source_url) if payload.source_url else f"https://manual-import.local/import/{payload.external_post_id}",
        original_publication_date=payload.original_publication_date,
        media_asset_ids=[str(item.id) for item in assets],
    )
    db.add(post)
    db.flush()
    for index, asset in enumerate(assets):
        asset.post_id = post.id
        asset.position = index
    db.commit()
    db.refresh(post)
    return serialize_post(post, source.name, db)


@router.get("/{post_id}")
def get_post(post_id: UUID, db: Session = Depends(get_db), user=Depends(get_current_user)):
    row = db.query(Post, Source.name).join(Source).filter(Post.id == post_id, Post.deleted_at.is_(None)).first()
    if not row:
        raise HTTPException(404, "Post not found")
    return serialize_post(row[0], row[1], db)


@router.patch("/{post_id}")
def edit_post(post_id: UUID, payload: PostEdit, db: Session = Depends(get_db), user=Depends(get_current_user)):
    post = db.get(Post, post_id)
    if not post or post.deleted_at:
        raise HTTPException(404, "Post not found")
    media_ids = [str(item) for item in (payload.media_asset_ids if payload.media_asset_ids is not None else [
        UUID(str(item)) for item in (post.media_asset_ids or [])
    ])]
    if len(media_ids) != len(set(media_ids)):
        raise HTTPException(422, "Duplicate media identifiers are not allowed")
    assets = db.query(MediaAsset).filter(
        MediaAsset.id.in_([UUID(item) for item in media_ids]),
        MediaAsset.is_deleted.is_(False),
        MediaAsset.permission_status == "PERMITTED",
    ).all() if media_ids else []
    if len(assets) != len(media_ids):
        raise HTTPException(422, "All selected media files must exist and be permitted")
    old_asset_ids = [UUID(str(item)) for item in (post.media_asset_ids or [])]
    old_assets = db.query(MediaAsset).filter(MediaAsset.id.in_(old_asset_ids)).all() if old_asset_ids else []
    result = db.execute(
        update(Post)
        .where(Post.id == post_id, Post.edit_version == payload.expected_version, Post.deleted_at.is_(None))
        .values(
            edited_content=payload.edited_content,
            hashtags=payload.hashtags,
            edit_version=Post.edit_version + 1,
            status="EDITING",
            media_asset_ids=media_ids,
        )
    )
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "Post changed since your last edit. Reload before saving.")
    selected_ids = set(media_ids)
    for asset in old_assets:
        if str(asset.id) not in selected_ids and asset.post_id == post.id:
            asset.post_id = None
    by_id = {str(asset.id): asset for asset in assets}
    for position, identifier in enumerate(media_ids):
        by_id[identifier].post_id = post.id
        by_id[identifier].position = position
    db.commit()
    post = db.get(Post, post_id)
    source = db.get(Source, post.source_id)
    return serialize_post(post, source.name, db)


@router.post("/{post_id}/submit-review")
def submit_for_review(post_id: UUID, db: Session = Depends(get_db), user=Depends(get_current_user)):
    post = db.get(Post, post_id)
    if not post or post.deleted_at:
        raise HTTPException(404, "Post not found")
    if post.status not in {"COLLECTED", "EDITING", "REJECTED"}:
        raise HTTPException(409, "Post cannot be submitted for review from its current state")
    post.status = "PENDING_REVIEW"
    db.commit()
    return {"id": str(post.id), "status": post.status}


@router.post("/{post_id}/archive")
def archive_post(post_id: UUID, db: Session = Depends(get_db), user=Depends(get_current_user)):
    post = db.get(Post, post_id)
    if not post or post.deleted_at:
        raise HTTPException(404, "Post not found")
    post.status = "ARCHIVED"
    db.commit()
    return {"id": str(post.id), "status": post.status}


@router.delete("/{post_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_post(post_id: UUID, db: Session = Depends(get_db), user=Depends(get_current_user)):
    post = db.get(Post, post_id)
    if not post or post.deleted_at:
        raise HTTPException(404, "Post not found")
    post.status = "ARCHIVED"
    post.deleted_at = datetime.now(timezone.utc)
    db.commit()


@router.post("/bulk")
def bulk_action(payload: BulkPostAction, db: Session = Depends(get_db), user=Depends(get_current_user)):
    posts = db.query(Post).filter(Post.id.in_(payload.post_ids), Post.deleted_at.is_(None)).all()
    if len(posts) != len(set(payload.post_ids)):
        raise HTTPException(404, "One or more posts were not found")
    now = datetime.now(timezone.utc)
    for post in posts:
        if payload.action in {"archive", "delete"}:
            post.status = "ARCHIVED"
            if payload.action == "delete":
                post.deleted_at = now
        elif post.status in {"COLLECTED", "EDITING", "REJECTED"}:
            post.status = "PENDING_REVIEW"
        else:
            raise HTTPException(409, f"Post {post.id} cannot be submitted for review")
    db.commit()
    return {"updated": len(posts), "action": payload.action}


def _decision(post_id: UUID, decision: str, payload: ApprovalDecision, db: Session, user):
    post = db.get(Post, post_id)
    if not post or post.deleted_at:
        raise HTTPException(404, "Post not found")
    valid_states = {"PENDING_REVIEW"} if decision in {"APPROVED", "REJECTED"} else {"PENDING_REVIEW", "REJECTED"}
    if post.status not in valid_states:
        raise HTTPException(409, "Post is not awaiting this review action")
    post.status = decision
    db.add(Approval(post_id=post.id, user_id=user.id, decision=decision, note=payload.note))
    db.commit()
    return {"id": str(post.id), "status": post.status}


@approval_router.get("")
def list_pending_approvals(db: Session = Depends(get_db), user=Depends(get_current_user)):
    rows = db.query(Post, Source.name).join(Source).filter(
        Post.status == "PENDING_REVIEW", Post.deleted_at.is_(None)
    ).order_by(Post.collected_at.asc()).all()
    return [serialize_post(post, name, db) for post, name in rows]


@approval_router.get("/{post_id}/history")
def approval_history(post_id: UUID, db: Session = Depends(get_db), user=Depends(get_current_user)):
    if not db.get(Post, post_id):
        raise HTTPException(404, "Post not found")
    rows = db.query(Approval, User.full_name, User.email).join(User).filter(
        Approval.post_id == post_id
    ).order_by(Approval.created_at.desc()).all()
    return [{
        "id": str(approval.id),
        "decision": approval.decision,
        "note": approval.note,
        "user_name": name,
        "user_email": email,
        "created_at": approval.created_at,
    } for approval, name, email in rows]


@approval_router.post("/{post_id}/approve")
def approve_post(post_id: UUID, payload: ApprovalDecision, db: Session = Depends(get_db), user=Depends(get_current_user)):
    return _decision(post_id, "APPROVED", payload, db, user)


@approval_router.post("/{post_id}/reject")
def reject_post(post_id: UUID, payload: ApprovalDecision, db: Session = Depends(get_db), user=Depends(get_current_user)):
    return _decision(post_id, "REJECTED", payload, db, user)


@approval_router.post("/{post_id}/return-for-editing")
def return_for_editing(post_id: UUID, payload: ApprovalDecision, db: Session = Depends(get_db), user=Depends(get_current_user)):
    return _decision(post_id, "EDITING", payload, db, user)
