from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from sqlalchemy import and_, func, update
from sqlalchemy.orm import Session
from ..models import ConnectedAccount, MediaAsset, Page, Post, ScheduledPost, SchedulingSettings, Source
from .facebook_sources import source_page_id

ACTIVE_SCHEDULE_STATES = ("QUEUED", "PUBLISHING", "PUBLISHED", "UNKNOWN", "NEEDS_RECONCILIATION")
PUBLISHING_STATES = ("QUEUED", "PUBLISHING")


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("A timezone-aware date and time is required")
    return value.astimezone(timezone.utc)


def as_aware_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def source_text_is_unedited(original_content: str, edited_content: str | None) -> bool:
    original = " ".join((original_content or "").split()).casefold()
    if not original:
        return False
    edited = " ".join((edited_content or "").split()).casefold()
    return not edited or edited == original


def settings_for(db: Session, user_id) -> SchedulingSettings:
    row = db.query(SchedulingSettings).filter_by(user_id=user_id).first()
    if row:
        return row
    row = SchedulingSettings(user_id=user_id)
    db.add(row)
    db.flush()
    return row


def settings_json(row: SchedulingSettings) -> dict:
    return {
        "timezone": row.timezone,
        "time_slots": row.time_slots or [],
        "working_days": row.working_days or [],
        "daily_limit": row.daily_limit,
        "auto_schedule_enabled": row.auto_schedule_enabled,
        "publishing_paused": row.publishing_paused,
    }


def selected_page(db: Session) -> Page | None:
    page = db.query(Page).filter_by(
        is_selected=True,
        is_connected=True,
        connection_status="CONNECTED",
    ).first()
    if not page or not page.token_reference:
        return None
    account = db.get(ConnectedAccount, page.token_reference)
    if not account or (account.expires_at and as_aware_utc(account.expires_at) <= datetime.now(timezone.utc)):
        return None
    return page


def publication_snapshot(db: Session, post: Post) -> tuple[str, list[dict]]:
    if source_text_is_unedited(post.original_content, post.edited_content):
        raise ValueError("Rewrite the source content before scheduling; source text cannot be published unchanged")
    message = post.edited_content if post.edited_content is not None else post.original_content
    tags = []
    for tag in post.hashtags or []:
        normalized = str(tag).strip().lstrip("#")
        if normalized:
            tags.append(f"#{normalized}")
    if tags:
        message = f"{message.rstrip()}\n\n{' '.join(tags)}" if message.strip() else " ".join(tags)
    asset_ids = [str(item) for item in (post.media_asset_ids or [])]
    if len(asset_ids) != len(set(asset_ids)):
        raise ValueError("Post contains duplicate media references")
    assets_by_id = {
        str(asset.id): asset
        for asset in db.query(MediaAsset).filter(
            MediaAsset.id.in_(asset_ids),
            MediaAsset.is_deleted.is_(False),
            MediaAsset.permission_status == "PERMITTED",
            MediaAsset.rights_basis.is_not(None),
            MediaAsset.rights_confirmed_by_user_id.is_not(None),
            MediaAsset.rights_confirmed_at.is_not(None),
        ).all()
    } if asset_ids else {}
    if len(assets_by_id) != len(asset_ids):
        raise ValueError("All scheduled images must remain active and permitted")
    if any(asset.owner_user_id != post.owner_user_id for asset in assets_by_id.values()):
        raise ValueError("Scheduled images must belong to the same owner as the post")
    snapshot = [{
        "id": identifier,
        "object_key": assets_by_id[identifier].object_key,
        "file_name": assets_by_id[identifier].file_name,
        "mime_type": assets_by_id[identifier].mime_type,
        "sha256": assets_by_id[identifier].sha256,
    } for identifier in asset_ids]
    return message, snapshot


def _is_source_page_destination(db: Session, post: Post, page: Page) -> bool:
    source = db.get(Source, post.source_id)
    if not source:
        return False
    reads_facebook_page = source.source_type == "facebook_page" or (
        source.source_type == "external" and source.access_method.lower() == "meta_graph_api"
    )
    source_id = source_page_id(source) if reads_facebook_page else None
    return bool(source_id and page.external_id and source_id == page.external_id.strip())


def _ensure_destination_is_not_source(db: Session, post: Post, page: Page) -> None:
    if _is_source_page_destination(db, post, page):
        raise ValueError("The publishing destination cannot be the Facebook Page used as this post's source")


def _lock_daily_settings(db: Session, row: SchedulingSettings) -> None:
    # PostgreSQL's UPDATE acquires a row lock until the surrounding transaction commits.
    db.execute(
        update(SchedulingSettings)
        .where(SchedulingSettings.id == row.id)
        .values(updated_at=SchedulingSettings.updated_at)
    )


def day_schedules(db: Session, page_id, local_day: date, tz: ZoneInfo) -> list[ScheduledPost]:
    start = datetime.combine(local_day, time.min, tzinfo=tz).astimezone(timezone.utc)
    end = datetime.combine(local_day + timedelta(days=1), time.min, tzinfo=tz).astimezone(timezone.utc)
    return db.query(ScheduledPost).filter(
        ScheduledPost.page_id == page_id,
        ScheduledPost.scheduled_at >= start,
        ScheduledPost.scheduled_at < end,
        ScheduledPost.status.in_(ACTIVE_SCHEDULE_STATES),
    ).all()


def validate_manual_slot(
    db: Session,
    page: Page,
    row: SchedulingSettings,
    scheduled_at: datetime,
    *,
    override_rules: bool,
) -> datetime:
    scheduled_utc = as_utc(scheduled_at)
    now = datetime.now(timezone.utc)
    if scheduled_utc <= now:
        raise ValueError("Scheduled time must be in the future")
    if override_rules:
        return scheduled_utc
    tz = ZoneInfo(row.timezone)
    local_time = scheduled_utc.astimezone(tz)
    if local_time.weekday() not in (row.working_days or []):
        raise ValueError("This date is outside configured publishing days")
    local_clock = local_time.strftime("%H:%M")
    if not any(slot.get("enabled") and slot.get("time") == local_clock for slot in (row.time_slots or [])):
        raise ValueError("Choose an enabled publishing time slot or explicitly override the rules")
    current_day_schedules = day_schedules(db, page.id, local_time.date(), tz)
    if len(current_day_schedules) >= row.daily_limit:
        raise ValueError("The configured daily publishing limit has been reached")
    if any(as_aware_utc(item.scheduled_at) == scheduled_utc for item in current_day_schedules):
        raise ValueError("This publishing slot is already occupied")
    return scheduled_utc


def _next_available_slot(
    db: Session,
    page: Page,
    row: SchedulingSettings,
    start_at: datetime,
) -> datetime | None:
    tz = ZoneInfo(row.timezone)
    local_now = as_utc(start_at).astimezone(tz)
    enabled_slots = sorted(
        (slot["time"] for slot in (row.time_slots or []) if slot.get("enabled")),
    )
    for offset in range(31):
        candidate_day = local_now.date() + timedelta(days=offset)
        if candidate_day.weekday() not in (row.working_days or []):
            continue
        existing = day_schedules(db, page.id, candidate_day, tz)
        if len(existing) >= row.daily_limit:
            continue
        taken = {as_aware_utc(item.scheduled_at) for item in existing}
        for slot in enabled_slots:
            hours, minutes = (int(part) for part in slot.split(":"))
            local_candidate = datetime.combine(candidate_day, time(hours, minutes), tzinfo=tz)
            candidate = local_candidate.astimezone(timezone.utc)
            if candidate < as_utc(start_at) or candidate in taken:
                continue
            return candidate
    return None


def _schedule_post(db: Session, post: Post, page: Page, row: SchedulingSettings, scheduled_at: datetime, owner_user_id):
    _ensure_destination_is_not_source(db, post, page)
    message, media = publication_snapshot(db, post)
    existing = db.query(ScheduledPost).filter_by(post_id=post.id).first()
    if existing:
        if existing.status not in {"CANCELLED", "MISSED"}:
            raise ValueError("This post already has a publishing record; use retry or reconciliation instead")
        existing.page_id = page.id
        existing.owner_user_id = owner_user_id
        existing.scheduled_at = scheduled_at
        existing.status = "QUEUED"
        existing.content_version = post.edit_version
        existing.content_snapshot = message
        existing.media_snapshot = media
        existing.claim_token = None
        existing.claimed_at = None
        existing.upcoming_notification_sent_at = None
        scheduled = existing
    else:
        scheduled = ScheduledPost(
            post_id=post.id,
            page_id=page.id,
            owner_user_id=owner_user_id,
            scheduled_at=scheduled_at,
            status="QUEUED",
            content_version=post.edit_version,
            content_snapshot=message,
            media_snapshot=media,
        )
        db.add(scheduled)
    post.status = "SCHEDULED"
    return scheduled


def create_manual_schedule(
    db: Session,
    *,
    post: Post,
    page: Page,
    row: SchedulingSettings,
    scheduled_at: datetime,
    owner_user_id,
    override_rules: bool = False,
) -> ScheduledPost:
    if post.status != "APPROVED" or post.deleted_at is not None:
        raise ValueError("Only active approved posts may be scheduled")
    _ensure_destination_is_not_source(db, post, page)
    _lock_daily_settings(db, row)
    normalized_time = validate_manual_slot(
        db, page, row, scheduled_at, override_rules=override_rules
    )
    result = db.execute(
        update(Post)
        .where(Post.id == post.id, Post.status == "APPROVED", Post.deleted_at.is_(None))
        .values(status="SCHEDULED")
    )
    if result.rowcount != 1:
        raise ValueError("Post is no longer approved")
    scheduled = _schedule_post(db, post, page, row, normalized_time, owner_user_id)
    return scheduled


def auto_schedule_approved(db: Session, user_id, post_ids: list | None = None) -> list[ScheduledPost]:
    row = settings_for(db, user_id)
    if not row.auto_schedule_enabled or row.publishing_paused:
        return []
    page = selected_page(db)
    if not page:
        return []
    _lock_daily_settings(db, row)
    query = db.query(Post).filter(Post.status == "APPROVED", Post.deleted_at.is_(None))
    if post_ids:
        query = query.filter(Post.id.in_(post_ids))
    candidates = query.order_by(Post.created_at.asc()).limit(100).all()
    scheduled: list[ScheduledPost] = []
    cursor = datetime.now(timezone.utc)
    for post in candidates:
        if _is_source_page_destination(db, post, page):
            continue
        existing = db.query(ScheduledPost).filter_by(post_id=post.id).first()
        if existing and existing.status != "CANCELLED":
            continue
        slot = _next_available_slot(db, page, row, cursor)
        if slot is None:
            break
        result = db.execute(
            update(Post)
            .where(Post.id == post.id, Post.status == "APPROVED", Post.deleted_at.is_(None))
            .values(status="SCHEDULED")
        )
        if result.rowcount != 1:
            continue
        try:
            item = _schedule_post(db, post, page, row, slot, user_id)
            db.flush()
        except Exception:
            db.rollback()
            raise
        scheduled.append(item)
        cursor = slot + timedelta(minutes=1)
    return scheduled
