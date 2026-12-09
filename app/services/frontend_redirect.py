from ipaddress import ip_address
from urllib.parse import urlencode, urlsplit


PRODUCTION_FRONTEND_BASE_URL = "https://content-hunter-fe.vercel.app"
LOCAL_FRONTEND_BASE_URL = "http://localhost:3000"


def _is_local_host(host: str) -> bool:
    normalized = host.lower().rstrip(".")
    if normalized == "localhost" or normalized.endswith(".localhost"):
        return True
    try:
        address = ip_address(normalized)
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


def resolve_frontend_base_url(environment: str, configured_base_url: str | None) -> str:
    base_url = (configured_base_url or "").strip().rstrip("/")
    if environment.lower() not in {"prod", "production"}:
        return base_url or LOCAL_FRONTEND_BASE_URL

    try:
        parsed = urlsplit(base_url)
        host = parsed.hostname
    except ValueError:
        host = None
        parsed = None

    if (
        parsed is None
        or parsed.scheme.lower() != "https"
        or not host
        or _is_local_host(host)
    ):
        return PRODUCTION_FRONTEND_BASE_URL
    return base_url


def facebook_settings_redirect_url(
    environment: str,
    configured_base_url: str | None,
    locale: str,
    **params: str,
) -> str:
    safe_locale = locale if locale in {"vi", "en"} else "vi"
    base_url = resolve_frontend_base_url(environment, configured_base_url)
    query = urlencode(params)
    suffix = f"?{query}" if query else ""
    return f"{base_url}/{safe_locale}/settings/facebook{suffix}"
