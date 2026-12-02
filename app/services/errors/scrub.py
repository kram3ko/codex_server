"""Sentry: що SDK збирає сам і `before_send` фільтр.

Знімає чутливе з request/breadcrumb payload'ів до того як event ляже у Bugsink.
LLM пізніше читає це через MCP `get_error` — будь-який витік (Authorization,
user prompts у breadcrumb'ах) бачить codex-cli sidecar.
"""

from sentry_sdk.types import DataCollectionUserOptions, Event, Hint

_REDACTED = "[redacted]"
_SENSITIVE_HEADERS = frozenset(
    {
        "authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "x-auth-token",
        "proxy-authorization",
    }
)
# Terms the SDK's migration guide adds to its own denylist to keep what
# `send_default_pii=False` used to keep out: forwarding and client-address keys.
_CLIENT_ADDRESS_TERMS = ["forwarded", "-ip", "remote-", "via", "-user"]
# What the SDK may attach to an event by itself: no user identity, cookies,
# request bodies, query or command arguments, or model and tool payloads.
DATA_COLLECTION: DataCollectionUserOptions = {
    "user_info": False,
    "cookies": {"mode": "off"},
    "http_headers": {"request": {"mode": "denylist", "terms": _CLIENT_ADDRESS_TERMS}},
    "http_bodies": [],
    "url_query_params": {"mode": "denylist", "terms": _CLIENT_ADDRESS_TERMS},
    "graphql": {"document": False, "variables": False},
    "gen_ai": {"inputs": False, "outputs": False},
    "mcp": {"inputs": False, "outputs": False},
    "database_query_data": False,
    "queues": False,
    "stack_frame_variables": {"mode": "denylist"},
}
# Транзієнтні події інфраструктури — гарантовано не наші баги, тільки шумлять.
_DROP_LOG_PATTERNS = (
    "Failed to fetch updates",  # aiogram polling-blip до Telegram, true noise
)


def scrub_event(event: Event, _hint: Hint) -> Event | None:
    logentry = event.get("logentry")
    raw_msg = (logentry or {}).get("message") if isinstance(logentry, dict) else None
    if not raw_msg:
        raw_msg = event.get("message")
    msg = raw_msg if isinstance(raw_msg, str) else ""
    if any(p in msg for p in _DROP_LOG_PATTERNS):
        return None

    request = event.get("request")
    if isinstance(request, dict):
        _scrub_headers(request.get("headers"))
        _scrub_headers(request.get("cookies"))
        if "data" in request:
            request["data"] = _REDACTED
        env = request.get("env")
        if isinstance(env, dict):
            _scrub_headers(env)

    breadcrumbs = event.get("breadcrumbs")
    crumbs_values = breadcrumbs.get("values", []) if isinstance(breadcrumbs, dict) else []
    for breadcrumb in crumbs_values or []:
        if not isinstance(breadcrumb, dict):
            continue
        data = breadcrumb.get("data")
        if isinstance(data, dict):
            _scrub_headers(data)
    return event


def _scrub_headers(payload: object) -> None:
    if not isinstance(payload, dict):
        return
    for key in list(payload.keys()):
        if str(key).lower() in _SENSITIVE_HEADERS:
            payload[key] = _REDACTED
