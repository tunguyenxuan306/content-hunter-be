from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

from ..core.config import settings
from ..integrations.meta import MetaAPIError, MetaGraphClient
from ..models import ConnectedAccount, Page, Source
from .token_vault import decrypt_credentials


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


async def collect_meta_page(source: Source, db) -> list[dict]:
    """Read text posts via Graph API; never scrape or download/reuse remote media."""
    page_id = page_id_for_source(source)
    if not page_id:
        raise RuntimeError("Thiếu ID Page. Hãy nhập ID Page số trong trường ID nguồn bên ngoài.")

    token = None
    page = db.query(Page).filter(Page.external_id == page_id, Page.is_connected.is_(True)).first()
    if page and page.token_reference:
        account = db.get(ConnectedAccount, page.token_reference)
        if account:
            credentials = decrypt_credentials(account.encrypted_credentials)
            token = (credentials.get("page_tokens") or {}).get(page_id)

    if not token:
        # PPCA is an app-level approval, not implied by OAuth scopes. Keep disabled
        # until the app owner confirms Meta approval and sets this server flag.
        if not settings.meta_public_page_access_enabled:
            raise RuntimeError("Page bên ngoài đang chờ Meta phê duyệt Page Public Content Access (PPCA).")
        account = db.query(ConnectedAccount).filter_by(provider="meta").order_by(ConnectedAccount.created_at.desc()).first()
        if not account:
            raise RuntimeError("Chưa kết nối tài khoản Meta OAuth.")
        if "pages_read_engagement" not in (account.granted_permissions or []):
            raise RuntimeError("Tài khoản Meta chưa cấp pages_read_engagement.")
        credentials = decrypt_credentials(account.encrypted_credentials)
        token = credentials.get("user_access_token")

    if not isinstance(token, str) or not token:
        raise RuntimeError("Không tìm thấy token Meta hợp lệ cho Page này.")

    payload = await MetaGraphClient().get_page_posts(page_id, token, limit=100)
    rows = payload.get("data", [])
    if not isinstance(rows, list):
        raise MetaAPIError("Meta trả về dữ liệu Feed không hợp lệ.", code="META_INVALID_FEED")
    results = []
    for item in rows:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        message = item.get("message")
        if not isinstance(message, str) or not message.strip():
            continue
        results.append({
            "external_post_id": str(item["id"]),
            "original_content": message[:100000],
            "source_url": item.get("permalink_url") or source.source_url,
            "original_publication_date": parse_meta_datetime(item.get("created_time")),
        })
    return results
