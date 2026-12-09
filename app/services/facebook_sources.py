from datetime import datetime
from urllib.parse import parse_qs, urlsplit

from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..models import Source, SourcePermission

SOURCE_READ_PERMISSIONS = (
    "pages_show_list",
    "pages_read_engagement",
    "pages_read_user_content",
)
READABLE_PAGE_TASKS = {"CREATE_CONTENT", "MANAGE", "MODERATE"}


def source_page_id(source: Source) -> str | None:
    """Return an explicitly configured Page ID or a profile.php candidate to verify with Meta."""
    if source.external_id and source.external_id.strip():
        return source.external_id.strip()
    try:
        parsed = urlsplit(source.source_url)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    if (
        (host != "facebook.com" and not host.endswith(".facebook.com"))
        or parsed.path.rstrip("/").lower() != "/profile.php"
    ):
        return None
    values = parse_qs(parsed.query).get("id", [])
    if len(values) != 1 or not values[0].isdigit():
        return None
    return values[0]


def sync_managed_page_sources(
    db: Session,
    *,
    owner_user_id,
    candidate_page_ids: set[str],
    returned_page_ids: set[str],
    readable_page_ids: set[str],
    feed_verified_page_ids: set[str],
    granted_permissions: set[str],
    checked_at: datetime,
    feed_errors: dict[str, str],
) -> None:
    """Link only Graph-discovered managed Pages and persist verified read capability."""
    for source in db.query(Source).filter(
        Source.source_type == "facebook_page",
        or_(Source.owner_user_id == owner_user_id, Source.owner_user_id.is_(None)),
    ).all():
        if source.access_method.lower() != "meta_graph_api":
            continue
        page_id = source_page_id(source)
        if not page_id or page_id not in candidate_page_ids:
            continue

        for permission in SOURCE_READ_PERMISSIONS:
            row = db.query(SourcePermission).filter_by(
                source_id=source.id,
                permission=permission,
            ).first()
            if row is None:
                row = SourcePermission(source_id=source.id, permission=permission)
                db.add(row)
            row.granted = permission in granted_permissions
            row.granted_at = checked_at if row.granted else None

        if "pages_show_list" not in granted_permissions:
            source.status = "PENDING_AUTHORIZATION"
            source.error_message = "Meta permission pages_show_list is not granted."
            continue

        if page_id not in returned_page_ids:
            source.status = "PENDING_AUTHORIZATION"
            source.error_message = "Meta did not return this Page for the connected account."
            continue

        missing_permissions = set(SOURCE_READ_PERMISSIONS) - granted_permissions
        if missing_permissions:
            source.status = "PENDING_AUTHORIZATION"
            source.error_message = "Meta permissions not granted: " + ", ".join(sorted(missing_permissions))
            continue

        if page_id not in readable_page_ids:
            source.status = "PENDING_AUTHORIZATION"
            source.error_message = "The connected account does not have a Page task that permits reading Page posts."
            continue

        if page_id not in feed_verified_page_ids:
            source.status = "PENDING_AUTHORIZATION"
            error_code = feed_errors.get(page_id, "META_PAGE_ACCESS_UNVERIFIED")
            source.error_message = f"Meta Graph API did not verify Page feed access ({error_code})."
            continue

        # A URL query ID is persisted only after /me/accounts returned the same
        # Page ID and its Page token successfully read the Page feed.
        if not source.external_id:
            source.external_id = page_id
        source.status = "CONNECTED"
        source.error_message = None
