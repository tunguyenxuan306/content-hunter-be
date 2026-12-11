import hashlib
import re
import uuid
from datetime import datetime, timezone
from typing import Literal
from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from ..core.auth import get_current_user
from ..core.config import settings
from ..db import get_db
from ..models import MediaAsset, Post, ScheduledPost
from ..schemas import MediaOrderUpdate, MediaUpdate
from ..services.storage import PersistentStorageUnavailable, delete_media_objects, inspect_media, read_media, save_media
from ..services.access import require_owned_record, scope_to_user
from ..services.notifications import audit

router = APIRouter(prefix="/api/media", tags=["media"])


def _invalidate_post(db: Session, post: Post, user_id) -> None:
    if post.status == "PUBLISHED":
        raise HTTPException(409, "Published content media cannot be changed")
    post.status = "EDITING"
    post.edit_version += 1
    for schedule in db.query(ScheduledPost).filter(
        ScheduledPost.post_id == post.id, ScheduledPost.status == "QUEUED"
    ).all():
        schedule.status = "CANCELLED"
        schedule.claim_token = None
        schedule.claimed_at = None
    audit(db, user_id, "post_media_changed", "post", post.id, {"edit_version": post.edit_version})


def _asset_json(asset: MediaAsset) -> dict:
    return {
        "id": str(asset.id),
        "file_name": asset.file_name,
        "mime_type": asset.mime_type,
        "size_bytes": asset.size_bytes,
        "sha256": asset.sha256,
        "width": asset.width,
        "height": asset.height,
        "provenance": asset.provenance,
        "permission_status": asset.permission_status,
        "usage_permissions": asset.usage_permissions,
        "rights_basis": asset.rights_basis,
        "rights_holder": asset.rights_holder,
        "rights_evidence_url": asset.rights_evidence_url,
        "rights_confirmed_at": asset.rights_confirmed_at,
        "position": asset.position,
        "post_id": str(asset.post_id) if asset.post_id else None,
        "thumbnail_url": f"/api/media/{asset.id}/thumbnail",
        "file_url": f"/api/media/{asset.id}/file",
        "created_at": asset.created_at,
    }


def _safe_file_name(value: str) -> str:
    name = re.sub(r"[\x00-\x1f\x7f]", "", value.replace("\\", "/").rsplit("/", 1)[-1]).strip()
    if not name or name in {".", ".."}:
        raise HTTPException(422, "File name is invalid")
    return name[:255]


@router.get("")
def list_media(
    search: str | None = None,
    media_type: Literal["all", "image", "video"] = "all",
    sort: Literal["newest", "oldest", "name"] = "newest",
    page: int = 1,
    page_size: int = 30,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    if page < 1 or page_size < 1 or page_size > 100:
        raise HTTPException(422, "Invalid pagination values")
    query = db.query(MediaAsset).filter(MediaAsset.is_deleted.is_(False))
    query = scope_to_user(query, MediaAsset, user)
    if search:
        query = query.filter(MediaAsset.file_name.ilike(f"%{search.strip()}%"))
    if media_type == "image":
        query = query.filter(MediaAsset.mime_type.like("image/%"))
    elif media_type == "video":
        query = query.filter(MediaAsset.mime_type.like("video/%"))
    total = query.count()
    if sort == "oldest":
        ordering = (MediaAsset.created_at.asc(), MediaAsset.id.asc())
    elif sort == "name":
        ordering = (func.lower(MediaAsset.file_name).asc(), MediaAsset.created_at.desc(), MediaAsset.id.asc())
    else:
        ordering = (MediaAsset.created_at.desc(), MediaAsset.id.desc())
    assets = query.order_by(*ordering).offset((page - 1) * page_size).limit(page_size).all()
    usage_query = scope_to_user(db.query(MediaAsset).filter(MediaAsset.is_deleted.is_(False)), MediaAsset, user)
    usage = usage_query.with_entities(
        func.coalesce(func.sum(MediaAsset.size_bytes), 0)
    ).scalar()
    return {
        "items": [_asset_json(asset) for asset in assets],
        "total": total,
        "page": page,
        "page_size": page_size,
        "storage_usage_bytes": usage,
    }


@router.post("/upload", status_code=201)
async def upload_media(
    file: UploadFile = File(...),
    usage_permissions: str = Form(..., min_length=1, max_length=2000),
    confirm_rights: bool = Form(...),
    rights_holder: str | None = Form(default=None, max_length=255),
    rights_evidence_url: str | None = Form(default=None, max_length=2048),
    post_id: uuid.UUID | None = Form(default=None),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    if not confirm_rights:
        raise HTTPException(422, "Confirm that you have permission to use this image")
    if rights_evidence_url and not rights_evidence_url.startswith("https://"):
        raise HTTPException(422, "Rights evidence must use HTTPS")
    data = await file.read(settings.max_upload_bytes + 1)
    if not data:
        raise HTTPException(422, "Uploaded file is empty")
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, "Image exceeds the configured upload limit")
    try:
        mime_type, extension, width, height, thumbnail = await run_in_threadpool(
            inspect_media, data, file.content_type or ""
        )
    except ValueError as exc:
        raise HTTPException(415, str(exc)) from exc
    file_name = _safe_file_name(file.filename or f"upload{extension}")
    digest = hashlib.sha256(data).hexdigest()
    duplicate = scope_to_user(
        db.query(MediaAsset).filter_by(sha256=digest, is_deleted=False), MediaAsset, user
    ).first()
    if duplicate:
        raise HTTPException(409, {"code": "duplicate_media", "media_id": str(duplicate.id)})
    post = require_owned_record(db, Post, post_id, user) if post_id else None
    try:
        object_key, thumbnail_key = await run_in_threadpool(save_media, data, mime_type, thumbnail)
    except PersistentStorageUnavailable as exc:
        raise HTTPException(503, "Persistent media storage is not configured.") from exc
    asset = MediaAsset(
        owner_user_id=post.owner_user_id if post else user.id,
        post_id=post.id if post else None,
        object_key=object_key,
        thumbnail_key=thumbnail_key,
        file_name=file_name,
        mime_type=mime_type,
        size_bytes=len(data),
        sha256=digest,
        width=width,
        height=height,
        provenance="user_upload",
        permission_status="PERMITTED",
        usage_permissions=usage_permissions,
        rights_basis="USER_UPLOAD",
        rights_holder=rights_holder,
        rights_evidence_url=rights_evidence_url,
        rights_confirmed_by_user_id=user.id,
        rights_confirmed_at=datetime.now(timezone.utc),
        position=len(post.media_asset_ids or []) if post else 0,
    )
    try:
        db.add(asset)
        db.flush()
        if post:
            post.media_asset_ids = list(post.media_asset_ids or []) + [str(asset.id)]
            _invalidate_post(db, post, user.id)
        audit(db, user.id, "media_uploaded", "media_asset", asset.id, {
            "rights_basis": asset.rights_basis,
            "rights_evidence_provided": bool(asset.rights_evidence_url),
            "attached_to_post": bool(post),
        })
        db.commit()
        db.refresh(asset)
    except IntegrityError:
        db.rollback()
        delete_media_objects(object_key, thumbnail_key)
        duplicate = scope_to_user(
            db.query(MediaAsset).filter_by(sha256=digest, is_deleted=False), MediaAsset, user
        ).first()
        if duplicate:
            raise HTTPException(409, {"code": "duplicate_media", "media_id": str(duplicate.id)}) from None
        raise
    except Exception:
        db.rollback()
        delete_media_objects(object_key, thumbnail_key)
        raise
    return _asset_json(asset)


@router.patch("/{asset_id}")
def update_media(asset_id: uuid.UUID, payload: MediaUpdate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    asset = require_owned_record(db, MediaAsset, asset_id, user)
    if asset.is_deleted:
        raise HTTPException(404, "Media not found")
    if not payload.model_fields_set:
        raise HTTPException(422, "At least one media field must be updated")
    affected_posts: dict[str, Post] = {}
    if asset.post_id:
        attached_post = require_owned_record(db, Post, asset.post_id, user)
        affected_posts[str(attached_post.id)] = attached_post
    if payload.post_id:
        target_post = require_owned_record(db, Post, payload.post_id, user)
        affected_posts[str(target_post.id)] = target_post
    rights_changed = any(name in payload.model_fields_set for name in (
        "permission_status", "rights_basis", "rights_holder", "rights_evidence_url", "usage_permissions"
    ))
    if rights_changed and (payload.permission_status or asset.permission_status) == "PERMITTED":
        if not payload.confirm_rights or not (payload.rights_basis or asset.rights_basis):
            raise HTTPException(422, "Confirm the image rights and provide a rights basis before marking it permitted")
        asset.rights_confirmed_by_user_id = user.id
        asset.rights_confirmed_at = datetime.now(timezone.utc)
    if payload.permission_status is not None:
        asset.permission_status = payload.permission_status
        if payload.permission_status != "PERMITTED":
            asset.rights_confirmed_by_user_id = None
            asset.rights_confirmed_at = None
    if payload.rights_basis is not None:
        asset.rights_basis = payload.rights_basis
    if payload.rights_holder is not None:
        asset.rights_holder = payload.rights_holder
    if payload.rights_evidence_url is not None:
        asset.rights_evidence_url = str(payload.rights_evidence_url)
    if "post_id" in payload.model_fields_set:
        if payload.post_id is None:
            previous = db.get(Post, asset.post_id) if asset.post_id else None
            if previous:
                previous.media_asset_ids = [item for item in previous.media_asset_ids if str(item) != str(asset.id)]
            asset.post_id = None
        else:
            post = require_owned_record(db, Post, payload.post_id, user)
            if post.owner_user_id != asset.owner_user_id:
                raise HTTPException(404, "Post not found")
            previous = db.get(Post, asset.post_id) if asset.post_id else None
            if previous and previous.id != post.id:
                previous.media_asset_ids = [item for item in previous.media_asset_ids if str(item) != str(asset.id)]
            if str(asset.id) not in [str(item) for item in post.media_asset_ids or []]:
                post.media_asset_ids = list(post.media_asset_ids or []) + [str(asset.id)]
            asset.post_id = post.id
    if payload.position is not None:
        asset.position = payload.position
    if payload.usage_permissions is not None:
        asset.usage_permissions = payload.usage_permissions
    if payload.file_name is not None:
        asset.file_name = _safe_file_name(payload.file_name)
    if rights_changed or "post_id" in payload.model_fields_set:
        for post in affected_posts.values():
            _invalidate_post(db, post, user.id)
    audit(db, user.id, "media_updated", "media_asset", asset.id, {"rights_changed": rights_changed})
    db.commit()
    db.refresh(asset)
    return _asset_json(asset)


@router.delete("/{asset_id}", status_code=204)
def delete_media(asset_id: uuid.UUID, db: Session = Depends(get_db), user=Depends(get_current_user)):
    asset = require_owned_record(db, MediaAsset, asset_id, user)
    if asset.post_id:
        raise HTTPException(409, "Remove this image from its post before deleting it")
    if not asset.is_deleted:
        # Commit the logical deletion first. If the storage request or a later
        # database operation fails, an active media record never points at an
        # object that has already been permanently removed.
        asset.is_deleted = True
        db.commit()
    try:
        delete_media_objects(asset.object_key, asset.thumbnail_key)
    except PersistentStorageUnavailable as exc:
        raise HTTPException(503, "Persistent media storage is not configured.") from exc
    # DELETE is idempotent for an already soft-deleted asset, so callers may
    # retry cleanup after a partial or failed object-store deletion.


@router.get("/{asset_id}/{variant}")
def get_media_file(asset_id: uuid.UUID, variant: str, db: Session = Depends(get_db), user=Depends(get_current_user)):
    asset = require_owned_record(db, MediaAsset, asset_id, user)
    if asset.is_deleted:
        raise HTTPException(404, "Media not found")
    if variant not in {"file", "thumbnail"}:
        raise HTTPException(404, "Media variant not found")
    if variant == "thumbnail" and not asset.thumbnail_key:
        raise HTTPException(404, "Thumbnail is not available for this media type")
    object_key = asset.object_key if variant == "file" else asset.thumbnail_key
    try:
        data = read_media(object_key)
    except PersistentStorageUnavailable as exc:
        raise HTTPException(503, "Persistent media storage is not configured.") from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, "Stored media object is missing") from exc
    content_type = asset.mime_type if variant == "file" else "image/webp"
    return Response(content=data, media_type=content_type, headers={"Cache-Control": "private, max-age=300"})


@router.put("/posts/{post_id}/order")
def reorder_post_media(post_id: uuid.UUID, payload: MediaOrderUpdate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    post = require_owned_record(db, Post, post_id, user)
    ids = [str(item) for item in payload.media_asset_ids]
    if len(ids) != len(set(ids)):
        raise HTTPException(422, "Duplicate media identifiers are not allowed")
    assets_query = db.query(MediaAsset).filter(
        MediaAsset.id.in_(payload.media_asset_ids), MediaAsset.is_deleted.is_(False)
    )
    assets = scope_to_user(assets_query, MediaAsset, user).all()
    if len(assets) != len(ids):
        raise HTTPException(422, "All selected images must exist and be active")
    if any(asset.owner_user_id != post.owner_user_id for asset in assets):
        raise HTTPException(422, "Selected media must belong to the same user as this post")
    by_id = {str(asset.id): asset for asset in assets}
    old_ids = [str(item) for item in (post.media_asset_ids or [])]
    result = db.execute(update(Post).where(
        Post.id == post.id,
        Post.edit_version == payload.expected_version,
        Post.deleted_at.is_(None),
    ).values(media_asset_ids=ids, edit_version=Post.edit_version + 1))
    if result.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "Post changed since your last edit. Reload before saving.")
    for asset_id in old_ids:
        if asset_id not in by_id:
            asset = db.get(MediaAsset, uuid.UUID(asset_id))
            if asset and asset.post_id == post.id:
                asset.post_id = None
    post.media_asset_ids = ids
    post.edit_version = payload.expected_version
    for position, identifier in enumerate(ids):
        by_id[identifier].post_id = post.id
        by_id[identifier].position = position
    _invalidate_post(db, post, user.id)
    db.commit()
    return {"post_id": str(post.id), "media_asset_ids": ids}
