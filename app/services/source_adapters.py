from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from ..core.config import settings
from ..integrations.meta import MetaAPIError, MetaGraphClient
from ..models import ConnectedAccount, Page, Source
from .facebook_sources import READABLE_PAGE_TASKS, SOURCE_READ_PERMISSIONS
from .token_vault import decrypt_credentials

MAX_POSTS_PER_SCAN = 1000
PAGE_SIZE = 100


@dataclass(frozen=True)
class PageCollection:
    posts: list[dict]
    truncated: bool = False
    engagement_available: bool = False
    next_cursor: str | None = None


def page_id_for_source(source: Source) -> str | None:
    if source.external_id and source.external_id.strip():
        return source.external_id.strip()
    parsed = urlparse(source.source_url)
    query_id = parse_qs(parsed.query).get("id", [None])[0]
    return query_id if query_id and query_id.isdigit() else None


def parse_meta_datetime(value: str | None) -> datetime:
    if value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def _engagement_metrics(item: dict) -> dict | None:
    shares = item.get("shares")
    comments = item.get("comments")
    reactions = item.get("reactions")
    observed = any(isinstance(value, dict) for value in (shares, comments, reactions))
    if not observed:
        return None

    def count(value: object) -> int | None:
        if not isinstance(value, dict):
            return None
        summary = value.get("summary")
        raw = summary.get("total_count") if isinstance(summary, dict) else value.get("count")
        return raw if isinstance(raw, int) and raw >= 0 else None

    return {
        "shares": count(shares),
        "comments": count(comments),
        "reactions": count(reactions),
        "observed_at": datetime.now(timezone.utc).isoformat(),
    }


def _managed_page_token(source: Source, page_id: str, db) -> tuple[str, ConnectedAccount]:
    page = db.query(Page).filter(
        Page.external_id == page_id,
        Page.owner_user_id == source.owner_user_id if source.owner_user_id else Page.owner_user_id.is_not(None),
        Page.is_connected.is_(True),
        Page.connection_status == "CONNECTED",
    ).first()
    if not page or not page.token_reference:
        raise RuntimeError("Facebook Page chưa được liên kết và xác minh qua OAuth của tài khoản quản lý.")
    account = db.get(ConnectedAccount, page.token_reference)
    if not account or account.provider != "meta" or account.user_id != page.owner_user_id:
        raise RuntimeError("Không tìm thấy tài khoản Meta OAuth sở hữu Page đã xác minh.")
    if account.expires_at:
        expires_at = account.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= datetime.now(timezone.utc):
            page.connection_status = "EXPIRED"
            page.is_connected = False
            page.is_selected = False
            raise MetaAPIError("Token Meta đã hết hạn. Hãy kết nối lại tài khoản quản lý Page.", code="190")
    missing = set(SOURCE_READ_PERMISSIONS) - set(account.granted_permissions or [])
    if missing:
        raise MetaAPIError(
            "Tài khoản chưa cấp đủ quyền đọc bài Page: " + ", ".join(sorted(missing)),
            code="FACEBOOK_PERMISSION_MISSING",
        )
    if not set(page.tasks or []).intersection(READABLE_PAGE_TASKS):
        raise MetaAPIError(
            "Tài khoản hiện không có tác vụ Page cho phép đọc bài viết.",
            code="FACEBOOK_PAGE_TASK_MISSING",
        )
    credentials = decrypt_credentials(account.encrypted_credentials)
    token = (credentials.get("page_tokens") or {}).get(page_id)
    if not isinstance(token, str) or not token:
        raise MetaAPIError("Không tìm thấy Page Access Token đã mã hóa cho Page này.", code="FACEBOOK_TOKEN_UNAVAILABLE")
    return token, account


def _public_page_token(source: Source) -> str:
    if not settings.meta_public_page_access_enabled:
        source.status = "PENDING_PPCA"
        raise RuntimeError("Page công khai đang chờ Meta phê duyệt Page Public Content Access (PPCA).")
    token = settings.meta_public_content_system_user_token
    if not token:
        source.status = "PENDING_PPCA"
        raise RuntimeError("PPCA đã được bật nhưng chưa cấu hình System User token an toàn trên backend.")
    return token


async def collect_meta_page(source: Source, db) -> PageCollection:
    """Collect actual Graph API text posts; managed Pages and PPCA Pages use separate credentials."""
    page_id = page_id_for_source(source)
    if not page_id:
        raise RuntimeError("Thiếu Page ID. Hãy nhập ID nguồn và xác minh Page qua Graph API.")

    if source.source_type == "facebook_page":
        token, _account = _managed_page_token(source, page_id, db)
    elif source.source_type == "external":
        token = _public_page_token(source)
    else:
        raise RuntimeError("Chỉ hỗ trợ đọc Facebook Page, không hỗ trợ Facebook Group hoặc loại nguồn này.")

    client = MetaGraphClient()
    results: list[dict] = []
    seen_cursors: set[str] = set()
    after: str | None = source.collection_cursor
    if after:
        seen_cursors.add(after)
    truncated = False
    metrics_available = False
    for _page_number in range(MAX_POSTS_PER_SCAN // PAGE_SIZE):
        limit = min(PAGE_SIZE, MAX_POSTS_PER_SCAN - len(results))
        try:
            payload = await client.get_page_posts(page_id, token, limit=limit, after=after, include_metrics=True)
        except MetaAPIError as exc:
            # Keep useful post collection when Meta rejects only optional engagement fields.
            if exc.code not in {"10", "100"}:
                raise
            if not any(word in str(exc).lower() for word in ("field", "comments", "reactions", "shares", "metric")):
                raise
            payload = await client.get_page_posts(page_id, token, limit=limit, after=after, include_metrics=False)

        rows = payload.get("data")
        if not isinstance(rows, list):
            raise MetaAPIError("Meta trả về dữ liệu bài viết không hợp lệ.", code="META_INVALID_FEED")
        for item in rows:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            message = item.get("message")
            if not isinstance(message, str) or not message.strip():
                continue
            metrics = _engagement_metrics(item)
            metrics_available = metrics_available or metrics is not None
            results.append({
                "external_post_id": str(item["id"]),
                "original_content": message[:100000],
                "source_url": item.get("permalink_url") or source.source_url,
                "original_publication_date": parse_meta_datetime(item.get("created_time")),
                "facebook_metrics": metrics,
            })

        paging = payload.get("paging")
        has_next = isinstance(paging, dict) and bool(paging.get("next"))
        if not has_next:
            after = None
            break
        cursors = paging.get("cursors") if isinstance(paging, dict) else None
        next_after = cursors.get("after") if isinstance(cursors, dict) else None
        if not isinstance(next_after, str) or not next_after or next_after in seen_cursors:
            raise MetaAPIError("Meta không trả cursor phân trang hợp lệ cho bài viết.", code="META_PAGINATION_CURSOR_INVALID")
        seen_cursors.add(next_after)
        after = next_after
    else:
        truncated = True

    if len(results) >= MAX_POSTS_PER_SCAN and isinstance(payload.get("paging"), dict) and payload["paging"].get("next"):
        truncated = True
    return PageCollection(
        posts=results,
        truncated=truncated,
        engagement_available=metrics_available,
        next_cursor=after if truncated else None,
    )
