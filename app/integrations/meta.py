from abc import ABC, abstractmethod
import asyncio
from dataclasses import dataclass
import hashlib
import hmac
from typing import Any
import json
import logging
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import httpx
from ..core.config import settings

MAX_META_PAGE_PHOTO_BYTES = 10 * 1024 * 1024


class _MetaURLLogFilter(logging.Filter):
    sensitive_query_parameters = {
        "access_token",
        "fb_exchange_token",
        "client_secret",
        "appsecret_proof",
        "code",
    }

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name != "httpx" or not isinstance(record.args, tuple) or len(record.args) < 2:
            return True
        url = str(record.args[1])
        parsed = urlsplit(url)
        if parsed.hostname not in {"graph.facebook.com", "www.facebook.com"} or not parsed.query:
            return True
        query = [
            (key, "[redacted]" if key.lower() in self.sensitive_query_parameters else value)
            for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        ]
        args = list(record.args)
        args[1] = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), parsed.fragment))
        record.args = tuple(args)
        return True


_httpx_logger = logging.getLogger("httpx")
if not any(isinstance(item, _MetaURLLogFilter) for item in _httpx_logger.filters):
    _httpx_logger.addFilter(_MetaURLLogFilter())


class MetaAPIError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        code: str,
        subcode: str | None = None,
        ambiguous: bool = False,
        payload: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.subcode = subcode
        self.ambiguous = ambiguous
        self.payload = payload or {}

    @property
    def rate_limited(self) -> bool:
        return self.code in {"4", "17", "32", "341", "613", "80001"} or self.subcode == "80001"


class PublishingDisabled(RuntimeError):
    pass


def _redact_payload(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: "[redacted]" if key.lower() in {
                "access_token", "token", "appsecret_proof", "client_secret", "fb_exchange_token",
            } else _redact_payload(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_payload(item) for item in value]
    return value


@dataclass(frozen=True)
class PublishMedia:
    file_name: str
    mime_type: str
    content: bytes


@dataclass(frozen=True)
class PublishResult:
    facebook_post_id: str
    response: dict[str, Any]


class MetaGraphClient:
    def __init__(self, *, api_version: str | None = None, transport: httpx.AsyncBaseTransport | None = None):
        self.api_version = api_version or settings.meta_graph_api_version
        self.base_url = f"https://graph.facebook.com/{self.api_version}"
        self.transport = transport

    async def request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        access_token: str | None = None,
        files: dict[str, tuple[str, bytes, str]] | None = None,
    ) -> dict[str, Any]:
        request_params = dict(params or {})
        request_data = dict(data or {})
        # Keep compatibility with callers that pass a token in params/data,
        # but move it to the Authorization header before constructing a URL.
        access_token = access_token or request_params.pop("access_token", None) or request_data.pop("access_token", None)
        request_params.pop("access_token", None)
        request_data.pop("access_token", None)
        headers: dict[str, str] = {}
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
            app_secret = settings.meta_app_secret
            if app_secret:
                proof = hmac.new(app_secret.encode("utf-8"), access_token.encode("utf-8"), hashlib.sha256).hexdigest()
                if method.upper() == "GET":
                    request_params["appsecret_proof"] = proof
                else:
                    request_data["appsecret_proof"] = proof

        response = None
        get_request = method.upper() == "GET"
        for attempt in range(3 if get_request else 1):
            try:
                async with httpx.AsyncClient(timeout=30, transport=self.transport) as client:
                    response = await client.request(
                        method,
                        f"{self.base_url}/{path.lstrip('/')}",
                        params=request_params,
                        data=request_data,
                        files=files,
                        headers=headers,
                    )
            except httpx.TimeoutException:
                if get_request and attempt < 2:
                    await asyncio.sleep(0.2 * (2 ** attempt))
                    continue
                raise MetaAPIError("Meta request timed out; its outcome may be unknown.", code="META_TIMEOUT", ambiguous=not get_request) from None
            except httpx.NetworkError:
                if get_request and attempt < 2:
                    await asyncio.sleep(0.2 * (2 ** attempt))
                    continue
                raise MetaAPIError("Meta could not be reached; its outcome may be unknown.", code="META_NETWORK_ERROR", ambiguous=not get_request) from None
            if response.status_code >= 500 and get_request and attempt < 2:
                await asyncio.sleep(0.2 * (2 ** attempt))
                continue
            break

        if response is None:
            raise MetaAPIError("Meta could not be reached.", code="META_NETWORK_ERROR")

        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        error = payload.get("error")
        if response.is_error or isinstance(error, dict):
            error = error if isinstance(error, dict) else {}
            code = str(error.get("code") or f"HTTP_{response.status_code}")
            message = str(error.get("message") or "Meta rejected the request.")
            secrets_to_redact = (
                access_token,
                settings.meta_app_secret,
                request_params.get("code"),
                request_params.get("fb_exchange_token"),
                request_data.get("code"),
                request_data.get("fb_exchange_token"),
            )
            for secret in secrets_to_redact:
                if secret:
                    message = message.replace(secret, "[redacted]")
            safe_payload = _redact_payload(payload)
            raise MetaAPIError(
                message[:2000],
                code=code,
                subcode=str(error.get("error_subcode")) if error.get("error_subcode") is not None else None,
                ambiguous=response.status_code >= 500,
                payload=safe_payload,
            )
        return payload

    async def exchange_code(self, code: str) -> dict[str, Any]:
        if not settings.meta_app_id or not settings.meta_app_secret or not settings.meta_redirect_uri:
            raise MetaAPIError("Meta OAuth is not configured on the server.", code="META_NOT_CONFIGURED")
        short_lived = await self.request_json(
            "GET",
            "/oauth/access_token",
            params={
                "client_id": settings.meta_app_id,
                "client_secret": settings.meta_app_secret,
                "redirect_uri": settings.meta_redirect_uri,
                "code": code,
            },
        )
        short_token = short_lived.get("access_token")
        if not isinstance(short_token, str) or not short_token:
            raise MetaAPIError("Meta did not return an access token.", code="META_TOKEN_MISSING")
        long_lived = await self.request_json(
            "GET",
            "/oauth/access_token",
            params={
                "grant_type": "fb_exchange_token",
                "client_id": settings.meta_app_id,
                "client_secret": settings.meta_app_secret,
                "fb_exchange_token": short_token,
            },
        )
        access_token = long_lived.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise MetaAPIError("Meta did not return a long-lived access token.", code="META_TOKEN_EXCHANGE_FAILED")
        return long_lived

    async def get_user(self, access_token: str) -> dict[str, Any]:
        return await self.request_json("GET", "/me", params={"fields": "id,name"}, access_token=access_token)

    async def get_permissions(self, access_token: str) -> list[dict[str, Any]]:
        payload = await self.request_json("GET", "/me/permissions", access_token=access_token)
        data = payload.get("data", [])
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []

    async def get_page_posts(
        self,
        page_id: str,
        access_token: str,
        *,
        limit: int = 100,
        after: str | None = None,
        include_metrics: bool = False,
    ) -> dict[str, Any]:
        """Read one Page posts page. Callers follow cursors, never Meta's token-bearing next URL."""
        fields = "id,message,created_time,permalink_url"
        if include_metrics:
            fields += ",shares,comments.limit(0).summary(true),reactions.limit(0).summary(true)"
        params: dict[str, Any] = {
            "fields": fields,
            "limit": min(max(limit, 1), 100),
        }
        if after:
            params["after"] = after
        return await self.request_json("GET", f"/{page_id}/posts", params=params, access_token=access_token)

    async def get_pages(self, access_token: str) -> list[dict[str, Any]]:
        """Discover every manageable Page by cursor without retaining paging.next URLs."""
        pages: list[dict[str, Any]] = []
        after: str | None = None
        seen_cursors: set[str] = set()
        for _ in range(100):
            params: dict[str, Any] = {
                "fields": "id,name,picture,access_token,tasks",
                "limit": 100,
            }
            if after:
                params["after"] = after
            payload = await self.request_json("GET", "/me/accounts", params=params, access_token=access_token)
            data = payload.get("data")
            if not isinstance(data, list):
                raise MetaAPIError("Meta returned an invalid Page list.", code="META_INVALID_PAGE_LIST")
            pages.extend(item for item in data if isinstance(item, dict))
            paging = payload.get("paging")
            has_next = isinstance(paging, dict) and bool(paging.get("next"))
            if not has_next:
                return pages
            cursors = paging.get("cursors") if isinstance(paging, dict) else None
            next_after = cursors.get("after") if isinstance(cursors, dict) else None
            if not isinstance(next_after, str) or not next_after or next_after in seen_cursors:
                raise MetaAPIError("Meta Page pagination did not provide a usable cursor.", code="META_PAGINATION_CURSOR_INVALID")
            seen_cursors.add(next_after)
            after = next_after
        raise MetaAPIError("Meta Page discovery exceeded its safe pagination bound.", code="META_PAGINATION_LIMIT")


class MetaPublisher(ABC):
    @abstractmethod
    async def publish(
        self,
        page_id: str,
        access_token: str,
        message: str,
        media: list[PublishMedia],
    ) -> PublishResult:
        raise NotImplementedError

    async def publish_text(self, page_id: str, access_token: str, message: str) -> dict[str, Any]:
        result = await self.publish(page_id, access_token, message, [])
        return result.response


class MetaGraphPublisher(MetaPublisher):
    def __init__(self, client: MetaGraphClient | None = None):
        self.client = client or MetaGraphClient()

    async def publish(
        self,
        page_id: str,
        access_token: str,
        message: str,
        media: list[PublishMedia],
    ) -> PublishResult:
        if len(media) > 10:
            raise ValueError("Meta publishing supports at most 10 images per post.")
        if not media:
            payload = await self.client.request_json(
                "POST", f"/{page_id}/feed", data={"message": message}, access_token=access_token
            )
            post_id = payload.get("id")
        elif len(media) == 1:
            item = media[0]
            if item.mime_type not in {"image/jpeg", "image/png"}:
                raise ValueError("Meta Page photo publishing supports JPEG and PNG images only.")
            if len(item.content) > MAX_META_PAGE_PHOTO_BYTES:
                raise ValueError("The selected image exceeds Meta's documented Page photo size limit.")
            payload = await self.client.request_json(
                "POST",
                f"/{page_id}/photos",
                data={"caption": message},
                access_token=access_token,
                files={"source": (item.file_name, item.content, item.mime_type)},
            )
            # A photo ID is not proof that a Page post exists. Only Meta's
            # explicit post_id confirms this single-photo publishing action.
            post_id = payload.get("post_id")
        else:
            photo_ids: list[str] = []
            for item in media:
                if item.mime_type not in {"image/jpeg", "image/png"}:
                    raise ValueError("Meta multi-photo publishing supports JPEG and PNG images only.")
                if len(item.content) > MAX_META_PAGE_PHOTO_BYTES:
                    raise ValueError("A selected image exceeds Meta's documented Page photo size limit.")
                uploaded = await self.client.request_json(
                    "POST",
                    f"/{page_id}/photos",
                    data={"published": "false"},
                    access_token=access_token,
                    files={"source": (item.file_name, item.content, item.mime_type)},
                )
                photo_id = uploaded.get("id")
                if not isinstance(photo_id, str) or not photo_id:
                    raise MetaAPIError("Meta did not return an uploaded photo ID.", code="META_PHOTO_ID_MISSING", ambiguous=True)
                photo_ids.append(photo_id)
            data: dict[str, Any] = {"message": message}
            data.update({
                f"attached_media[{index}]": json.dumps({"media_fbid": photo_id})
                for index, photo_id in enumerate(photo_ids)
            })
            payload = await self.client.request_json(
                "POST", f"/{page_id}/feed", data=data, access_token=access_token
            )
            post_id = payload.get("id")
        if not isinstance(post_id, str) or not post_id:
            raise MetaAPIError("Meta returned no Facebook post ID.", code="META_POST_ID_MISSING", ambiguous=True, payload=payload)
        return PublishResult(facebook_post_id=post_id, response=payload)


class DevelopmentPublisher(MetaPublisher):
    async def publish(
        self,
        page_id: str,
        access_token: str,
        message: str,
        media: list[PublishMedia],
    ) -> PublishResult:
        raise PublishingDisabled("Development adapter is enabled; no Facebook post was created.")


def create_publisher() -> MetaPublisher:
    if settings.meta_publishing_enabled:
        if not (settings.meta_app_id and settings.meta_app_secret and settings.meta_redirect_uri):
            raise PublishingDisabled("Meta publishing is enabled but OAuth credentials are incomplete.")
        return MetaGraphPublisher()
    return DevelopmentPublisher()
