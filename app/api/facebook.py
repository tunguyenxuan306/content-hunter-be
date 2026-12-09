from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import logging
import re
import secrets
from urllib.parse import urlencode
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import or_, update
from sqlalchemy.orm import Session
from ..core.auth import get_current_user, require_roles
from ..core.config import settings
from ..core.limiter import limiter
from ..db import get_db
from ..integrations.meta import MetaAPIError, MetaGraphClient
from ..models import (
    ConnectedAccount,
    FacebookOAuthState,
    Page,
    Post,
    ScheduledPost,
    Source,
)
from ..schemas import FacebookPageSelection
from ..services.notifications import audit, notify_user
from ..services.frontend_redirect import facebook_settings_redirect_url
from ..services.facebook_sources import READABLE_PAGE_TASKS, SOURCE_READ_PERMISSIONS, source_page_id, sync_managed_page_sources
from ..services.scheduling import selected_page
from ..services.token_vault import TokenVaultError, decrypt_credentials, encrypt_credentials

router = APIRouter(prefix="/api/facebook", tags=["facebook"])
logger = logging.getLogger(__name__)
OAUTH_COOKIE = "content_hunter_meta_oauth"
OAUTH_SCOPES = ("pages_show_list", "pages_read_engagement", "pages_read_user_content", "pages_manage_posts")
REQUIRED_PUBLISH_SCOPES = {"pages_show_list", "pages_read_engagement", "pages_manage_posts"}
_SAFE_OAUTH_ERROR_CODE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _validate_oauth_setup() -> None:
    if not (settings.meta_app_id and settings.meta_app_secret and settings.meta_redirect_uri):
        raise HTTPException(503, {"code": "meta_not_configured", "message": "Meta OAuth is not configured on the server."})
    try:
        encrypt_credentials({"configuration_check": True})
    except TokenVaultError as exc:
        raise HTTPException(503, {"code": "token_encryption_not_configured", "message": str(exc)}) from exc


def _frontend_redirect(locale: str, **params: str) -> RedirectResponse:
    location = facebook_settings_redirect_url(
        settings.environment,
        settings.frontend_base_url,
        locale,
        **params,
    )
    return RedirectResponse(location, status_code=303)


def _invalid_oauth_state_redirect() -> RedirectResponse:
    # Keep state validation strict while returning only a safe, generic UI error.
    # Do not clear the cookie here: an unsolicited callback must not cancel a pending flow.
    return _frontend_redirect("vi", status="error", reason="invalid_oauth_state")


def _safe_permission_state(account: ConnectedAccount | None) -> list[dict]:
    granted = set(account.granted_permissions or []) if account else set()
    return [{"name": name, "granted": name in granted} for name in OAUTH_SCOPES]


def _account_expired(account: ConnectedAccount | None, now: datetime | None = None) -> bool:
    if not account or not account.expires_at:
        return False
    expires_at = (
        account.expires_at.replace(tzinfo=timezone.utc)
        if account.expires_at.tzinfo is None
        else account.expires_at.astimezone(timezone.utc)
    )
    return expires_at <= (now or datetime.now(timezone.utc))


@router.post("/oauth/start")
@limiter.limit("5/minute")
def start_oauth(
    request: Request,
    response: Response,
    locale: str = Query(default="vi", pattern="^(vi|en)$"),
    db: Session = Depends(get_db),
    user=Depends(require_roles("admin")),
):
    _validate_oauth_setup()
    state = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    db.add(FacebookOAuthState(
        state_hash=hashlib.sha256(state.encode("utf-8")).hexdigest(),
        user_id=user.id,
        locale=locale,
        expires_at=now + timedelta(minutes=10),
    ))
    db.commit()
    authorization_url = (
        f"https://www.facebook.com/{settings.meta_graph_api_version}/dialog/oauth?"
        + urlencode({
            "client_id": settings.meta_app_id,
            "redirect_uri": settings.meta_redirect_uri,
            "response_type": "code",
            "scope": ",".join(OAUTH_SCOPES),
            "state": state,
        })
    )
    response.set_cookie(
        OAUTH_COOKIE,
        state,
        max_age=600,
        httponly=True,
        secure=settings.environment != "development",
        samesite="lax",
        path="/api/facebook/oauth/callback",
    )
    return {"authorization_url": authorization_url}


@router.get("/oauth/callback")
@limiter.limit("10/minute")
async def oauth_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: Session = Depends(get_db),
):
    cookie_state = request.cookies.get(OAUTH_COOKIE, "")
    if not state or not cookie_state or not hmac.compare_digest(state, cookie_state):
        return _invalid_oauth_state_redirect()
    state_hash = hashlib.sha256(state.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    try:
        oauth_state = db.query(FacebookOAuthState).filter(
            FacebookOAuthState.state_hash == state_hash,
            FacebookOAuthState.expires_at > now,
            FacebookOAuthState.consumed_at.is_(None),
        ).with_for_update().first()
        if not oauth_state:
            db.rollback()
            return _invalid_oauth_state_redirect()
        # One-time consumption is persisted before any external request.
        consumed = db.execute(update(FacebookOAuthState).where(
            FacebookOAuthState.id == oauth_state.id,
            FacebookOAuthState.consumed_at.is_(None),
            FacebookOAuthState.expires_at > now,
        ).values(consumed_at=now).execution_options(synchronize_session=False))
        if consumed.rowcount != 1:
            db.rollback()
            return _invalid_oauth_state_redirect()
        locale = oauth_state.locale
        user_id = oauth_state.user_id
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.error("Facebook OAuth state persistence failed (%s)", type(exc).__name__)
        return _frontend_redirect("vi", status="error", reason="oauth_callback_failed")
    if error or not code:
        redirect = _frontend_redirect(locale, status="denied")
        redirect.delete_cookie(OAUTH_COOKIE, path="/api/facebook/oauth/callback")
        return redirect
    try:
        _validate_oauth_setup()
        client = MetaGraphClient()
        token_data = await client.exchange_code(code)
        user_token = token_data["access_token"]
        meta_user = await client.get_user(user_token)
        permission_rows = await client.get_permissions(user_token)
        granted_permissions = sorted({
            row["permission"] for row in permission_rows
            if row.get("status") == "granted" and isinstance(row.get("permission"), str)
        })
        pages = await client.get_pages(user_token) if "pages_show_list" in granted_permissions else []
        prior_page_ids = {
            row[0] for row in db.query(Page.external_id).filter_by(owner_user_id=user_id).all()
        }
        db.query(Page).filter_by(owner_user_id=user_id).update({
            Page.is_selected: False,
            Page.is_connected: False,
            Page.connection_status: "DISCONNECTED",
            Page.token_reference: None,
        }, synchronize_session=False)
        page_tokens: dict[str, str] = {}
        saved_page_ids: set[str] = set()
        readable_page_ids: set[str] = set()
        for item in pages:
            page_id = item.get("id")
            page_name = item.get("name")
            page_token = item.get("access_token")
            if not all(isinstance(value, str) and value for value in (page_id, page_name, page_token)):
                continue
            existing = db.query(Page).filter_by(external_id=page_id).first()
            if existing and existing.owner_user_id not in {None, user_id}:
                continue
            picture = item.get("picture")
            picture_url = picture.get("data", {}).get("url") if isinstance(picture, dict) else None
            page_tasks = item.get("tasks", [])
            page_tasks = [task for task in page_tasks if isinstance(task, str)] if isinstance(page_tasks, list) else []
            if READABLE_PAGE_TASKS.intersection(page_tasks):
                readable_page_ids.add(page_id)
            if existing is None:
                existing = Page(external_id=page_id, name=page_name)
                db.add(existing)
            existing.owner_user_id = user_id
            existing.name = page_name
            existing.picture_url = picture_url if isinstance(picture_url, str) else None
            existing.tasks = page_tasks
            existing.connection_status = "CONNECTED"
            existing.is_connected = True
            existing.last_checked_at = now
            page_tokens[page_id] = page_token
            saved_page_ids.add(page_id)

        candidate_source_ids = {
            page_id
            for source in db.query(Source).filter(
                Source.source_type == "facebook_page",
                or_(Source.owner_user_id == user_id, Source.owner_user_id.is_(None)),
            ).all()
            if source.access_method.lower() == "meta_graph_api"
            and (page_id := source_page_id(source)) is not None
        }
        verified_feed_page_ids: set[str] = set()
        feed_errors: dict[str, str] = {}
        if set(SOURCE_READ_PERMISSIONS).issubset(granted_permissions):
            for page_id in candidate_source_ids.intersection(saved_page_ids):
                if page_id not in readable_page_ids:
                    feed_errors[page_id] = "FACEBOOK_PAGE_TASK_MISSING"
                    continue
                try:
                    feed = await client.get_page_posts(page_id, page_tokens[page_id], limit=1)
                    if isinstance(feed.get("data"), list):
                        verified_feed_page_ids.add(page_id)
                    else:
                        feed_errors[page_id] = "META_INVALID_PAGE_FEED"
                except MetaAPIError as exc:
                    feed_errors[page_id] = exc.code if _SAFE_OAUTH_ERROR_CODE.fullmatch(exc.code) else "META_PAGE_ACCESS_DENIED"

        account = db.query(ConnectedAccount).filter_by(user_id=user_id, provider="meta").first()
        encrypted_credentials = encrypt_credentials({
            "user_access_token": user_token,
            "page_tokens": page_tokens,
        })
        if account is None:
            account = ConnectedAccount(
                user_id=user_id,
                provider="meta",
                encrypted_credentials=encrypted_credentials,
            )
            db.add(account)
            db.flush()
        expires_in = token_data.get("expires_in")
        expires_at = now + timedelta(seconds=int(expires_in)) if isinstance(expires_in, (int, float)) else None
        account.encrypted_credentials = encrypted_credentials
        account.meta_user_id = meta_user.get("id") if isinstance(meta_user.get("id"), str) else None
        account.granted_permissions = granted_permissions
        account.expires_at = expires_at
        db.flush()
        db.query(Page).filter(
            Page.owner_user_id == user_id,
            Page.external_id.in_(saved_page_ids) if saved_page_ids else Page.external_id == "",
        ).update({Page.token_reference: account.id}, synchronize_session=False)
        sync_managed_page_sources(
            db,
            owner_user_id=user_id,
            candidate_page_ids=prior_page_ids.union(saved_page_ids, candidate_source_ids),
            returned_page_ids=saved_page_ids,
            readable_page_ids=readable_page_ids,
            feed_verified_page_ids=verified_feed_page_ids,
            granted_permissions=set(granted_permissions),
            checked_at=now,
            feed_errors=feed_errors,
        )
        audit(db, user_id, "meta_oauth_connected", "connected_account", account.id, {
            "permissions": granted_permissions,
            "page_count": len(saved_page_ids),
        })
        missing = [permission for permission in OAUTH_SCOPES if permission not in granted_permissions]
        db.commit()
        status_value = "connected" if not missing else "missing_permissions"
        redirect = _frontend_redirect(locale, status=status_value)
    except (MetaAPIError, TokenVaultError, KeyError, ValueError) as exc:
        db.rollback()
        # Only a stable, non-secret error code crosses the redirect boundary.
        error_code = exc.code if isinstance(exc, MetaAPIError) else "token_storage_error"
        if not _SAFE_OAUTH_ERROR_CODE.fullmatch(error_code):
            error_code = "oauth_callback_failed"
        redirect = _frontend_redirect(locale, status="error", reason=error_code)
    except HTTPException as exc:
        db.rollback()
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        error_code = detail.get("code")
        if error_code not in {"meta_not_configured", "token_encryption_not_configured"}:
            error_code = "oauth_callback_failed"
        redirect = _frontend_redirect(locale, status="error", reason=error_code)
    except Exception as exc:
        db.rollback()
        # Log only the exception class; provider responses can contain sensitive data.
        logger.error("Unexpected Facebook OAuth callback failure (%s)", type(exc).__name__)
        redirect = _frontend_redirect(locale, status="error", reason="oauth_callback_failed")
    redirect.delete_cookie(OAUTH_COOKIE, path="/api/facebook/oauth/callback")
    return redirect


@router.get("/status")
def facebook_status(db: Session = Depends(get_db), user=Depends(require_roles("admin"))):
    account = db.query(ConnectedAccount).filter_by(user_id=user.id, provider="meta").first()
    pages = db.query(Page).filter_by(owner_user_id=user.id).order_by(Page.name.asc()).all()
    expired = _account_expired(account)
    selected = next((page for page in pages if page.is_selected), None) if not expired else None
    return {
        "configured": bool(settings.meta_app_id and settings.meta_app_secret and settings.meta_redirect_uri),
        "connected": bool(account) and not expired,
        "expires_at": account.expires_at if account else None,
        "permissions": _safe_permission_state(account),
        "pages": [{
            "id": str(page.id),
            "external_id": page.external_id,
            "name": page.name,
            "picture_url": page.picture_url,
            "connection_status": "EXPIRED" if expired and page.is_connected else page.connection_status,
            "is_selected": page.is_selected and not expired,
            "tasks": page.tasks or [],
            "last_checked_at": page.last_checked_at,
        } for page in pages],
        "selected_page_id": str(selected.id) if selected else None,
        "publishing_enabled": settings.meta_publishing_enabled,
    }


@router.get("/destination")
def facebook_destination(db: Session = Depends(get_db), user=Depends(get_current_user)):
    page = selected_page(db)
    if not page:
        raise HTTPException(409, {"code": "facebook_page_not_selected", "message": "No authorized Facebook Page is selected."})
    if user.role != "admin" and page.owner_user_id != user.id:
        raise HTTPException(404, "Selected destination Page not found")
    return {"selected_page_id": str(page.id), "name": page.name}


@router.post("/connection/check")
@limiter.limit("10/minute")
async def check_connection(
    request: Request,
    db: Session = Depends(get_db),
    user=Depends(require_roles("admin")),
):
    account = db.query(ConnectedAccount).filter_by(user_id=user.id, provider="meta").first()
    if not account:
        raise HTTPException(404, "Meta account is not connected")
    try:
        credentials = decrypt_credentials(account.encrypted_credentials)
    except TokenVaultError as exc:
        raise HTTPException(503, {"code": "token_storage_error", "message": str(exc)}) from exc
    user_token = credentials.get("user_access_token")
    if not isinstance(user_token, str) or not user_token:
        raise HTTPException(503, {"code": "token_storage_error", "message": "The encrypted user token is missing."})
    try:
        client = MetaGraphClient()
        await client.get_user(user_token)
        permission_rows = await client.get_permissions(user_token)
        permissions = sorted({
            row["permission"] for row in permission_rows
            if row.get("status") == "granted" and isinstance(row.get("permission"), str)
        })
        pages = await client.get_pages(user_token) if "pages_show_list" in permissions else []
    except MetaAPIError as exc:
        if exc.code == "190":
            now = datetime.now(timezone.utc)
            account.expires_at = now
            for page in db.query(Page).filter_by(owner_user_id=user.id).all():
                page.connection_status = "EXPIRED"
                page.is_connected = False
                page.is_selected = False
                notify_user(
                    db, user.id, "authorization_expired", "workspace.publishing.authorizationExpired",
                    {"page_name": page.name}, entity_id=page.id,
                    dedupe_key=f"meta-expired-check:{page.id}:{now.date().isoformat()}",
                )
            audit(db, user.id, "meta_connection_expired", "connected_account", account.id)
            db.commit()
        raise HTTPException(502, {
            "code": exc.code,
            "message": "Meta could not verify the connection. Reconnect if authorization has expired.",
        }) from exc

    prior_selected = db.query(Page.external_id).filter_by(owner_user_id=user.id, is_selected=True).scalar()
    page_tokens: dict[str, str] = {}
    seen: set[str] = set()
    readable_page_ids: set[str] = set()
    now = datetime.now(timezone.utc)
    for item in pages:
        page_id, name, page_token = item.get("id"), item.get("name"), item.get("access_token")
        if not all(isinstance(value, str) and value for value in (page_id, name, page_token)):
            continue
        page = db.query(Page).filter_by(external_id=page_id).first()
        if page and page.owner_user_id not in {None, user.id}:
            continue
        if page is None:
            page = Page(external_id=page_id, name=name)
            db.add(page)
        page.owner_user_id = user.id
        page.name = name
        picture = item.get("picture")
        image_url = picture.get("data", {}).get("url") if isinstance(picture, dict) else None
        page.picture_url = image_url if isinstance(image_url, str) else None
        tasks = item.get("tasks", [])
        page.tasks = [task for task in tasks if isinstance(task, str)] if isinstance(tasks, list) else []
        if READABLE_PAGE_TASKS.intersection(page.tasks):
            readable_page_ids.add(page_id)
        page.connection_status = "CONNECTED"
        page.is_connected = True
        page.last_checked_at = now
        page_tokens[page_id] = page_token
        seen.add(page_id)
    for page in db.query(Page).filter_by(owner_user_id=user.id).all():
        if page.external_id not in seen:
            if page.is_selected or page.is_connected:
                notify_user(
                    db, user.id, "authorization_lost", "workspace.publishing.authorizationLost",
                    {"page_name": page.name}, entity_id=page.id,
                    dedupe_key=f"page-lost:{page.id}:{now.date().isoformat()}",
                )
            page.is_connected = False
            page.is_selected = False
            page.connection_status = "DISCONNECTED"
            page.token_reference = None
    account.granted_permissions = permissions
    account.encrypted_credentials = encrypt_credentials({
        "user_access_token": user_token,
        "page_tokens": page_tokens,
    })
    expires_in = credentials.get("expires_in")
    if isinstance(expires_in, (int, float)):
        account.expires_at = now + timedelta(seconds=int(expires_in))
    db.flush()
    for page in db.query(Page).filter_by(owner_user_id=user.id).all():
        page.token_reference = account.id if page.external_id in seen else None
        page.is_selected = page.external_id == prior_selected and page.external_id in seen
    candidate_source_ids = {
        page_id
        for source in db.query(Source).filter(
            Source.source_type == "facebook_page",
            or_(Source.owner_user_id == user.id, Source.owner_user_id.is_(None)),
        ).all()
        if source.access_method.lower() == "meta_graph_api"
        and (page_id := source_page_id(source)) is not None
    }
    verified_feed_page_ids: set[str] = set()
    feed_errors: dict[str, str] = {}
    if set(SOURCE_READ_PERMISSIONS).issubset(permissions):
        for page_id in candidate_source_ids.intersection(seen, readable_page_ids):
            try:
                feed = await client.get_page_posts(page_id, page_tokens[page_id], limit=1)
                if isinstance(feed.get("data"), list):
                    verified_feed_page_ids.add(page_id)
                else:
                    feed_errors[page_id] = "META_INVALID_PAGE_FEED"
            except MetaAPIError as exc:
                feed_errors[page_id] = exc.code if _SAFE_OAUTH_ERROR_CODE.fullmatch(exc.code) else "META_PAGE_ACCESS_DENIED"
    sync_managed_page_sources(
        db,
        owner_user_id=user.id,
        candidate_page_ids=candidate_source_ids,
        returned_page_ids=seen,
        readable_page_ids=readable_page_ids,
        feed_verified_page_ids=verified_feed_page_ids,
        granted_permissions=set(permissions),
        checked_at=now,
        feed_errors=feed_errors,
    )
    audit(db, user.id, "meta_connection_checked", "connected_account", account.id, {
        "permissions": permissions,
        "page_count": len(seen),
    })
    db.commit()
    return facebook_status(db, user)


@router.post("/pages/select")
@limiter.limit("10/minute")
def select_page(
    request: Request,
    payload: FacebookPageSelection,
    db: Session = Depends(get_db),
    user=Depends(require_roles("admin")),
):
    page = db.get(Page, payload.page_id)
    account = db.query(ConnectedAccount).filter_by(user_id=user.id, provider="meta").first()
    if not page or page.owner_user_id != user.id or page.connection_status != "CONNECTED" or not account:
        raise HTTPException(404, {"code": "authorized_page_not_found", "message": "The selected Page is not authorized by this account."})
    if _account_expired(account):
        raise HTTPException(409, {"code": "meta_authorization_expired", "message": "Reconnect the Meta account before selecting a Page."})
    permissions = set(account.granted_permissions or [])
    missing = REQUIRED_PUBLISH_SCOPES - permissions
    if missing:
        raise HTTPException(403, {
            "code": "missing_meta_permissions",
            "message": "The Meta app user has not granted all required Page permissions.",
            "missing_permissions": sorted(missing),
        })
    if not set(page.tasks or []).intersection({"CREATE_CONTENT", "MANAGE"}):
        raise HTTPException(403, {"code": "page_task_missing", "message": "This account cannot create Page content on the selected Page."})
    try:
        credentials = decrypt_credentials(account.encrypted_credentials)
    except TokenVaultError as exc:
        raise HTTPException(503, {"code": "token_storage_error", "message": str(exc)}) from exc
    if page.external_id not in credentials.get("page_tokens", {}):
        raise HTTPException(403, {"code": "page_token_missing", "message": "Meta did not provide an access token for this Page."})
    db.query(Page).filter(Page.is_selected.is_(True)).update({Page.is_selected: False}, synchronize_session=False)
    page.is_selected = True
    page.is_connected = True
    page.connection_status = "CONNECTED"
    page.token_reference = account.id
    page.last_checked_at = datetime.now(timezone.utc)
    audit(db, user.id, "facebook_page_selected", "page", page.id, {"external_page_id": page.external_id})
    db.commit()
    return {"selected_page_id": str(page.id), "name": page.name, "connection_status": page.connection_status}


@router.delete("/connection", status_code=204)
@limiter.limit("5/minute")
def disconnect_facebook(
    request: Request,
    db: Session = Depends(get_db),
    user=Depends(require_roles("admin")),
):
    account = db.query(ConnectedAccount).filter_by(user_id=user.id, provider="meta").first()
    if not account:
        return Response(status_code=204)
    now = datetime.now(timezone.utc)
    pages = db.query(Page).filter_by(owner_user_id=user.id).all()
    for page in pages:
        page.is_selected = False
        page.is_connected = False
        page.connection_status = "DISCONNECTED"
        page.token_reference = None
        schedules = db.query(ScheduledPost).filter_by(page_id=page.id, status="QUEUED").all()
        for schedule in schedules:
            schedule.status = "FAILED"
            schedule.claim_token = None
            schedule.claimed_at = None
            post = db.get(Post, schedule.post_id)
            if post and post.status == "SCHEDULED":
                post.status = "FAILED"
            notify_user(
                db,
                schedule.owner_user_id or user.id,
                "authorization_lost",
                "workspace.publishing.authorizationLost",
                {"page_name": page.name},
                entity_id=schedule.id,
                dedupe_key=f"authorization-lost:{schedule.id}",
            )
    db.delete(account)
    audit(db, user.id, "meta_disconnected", "connected_account", account.id, {"at": now.isoformat()})
    db.commit()
    return Response(status_code=204)
