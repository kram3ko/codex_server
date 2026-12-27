"""Bugsink read-through tools для Codex CLI.

Wraps `BugsinkClient` (HTTP до Bugsink REST API). Two-layer auth:
- MCP endpoint guarded by `MCP_CALLBACK_TOKEN` (sidecar-only network);
- per-thread identity з заголовка `X-Codex-Authz` (`require_identity`,
  роль з БД на кожен виклик); Bugsink бачить лише admin — guest-thread
  отримує ToolError.
Empty `BUGSINK_AUTH_TOKEN` → tool кидає зрозумілу ToolError замість 401.
"""

from typing import Annotated

import httpx2
from fastmcp.exceptions import ToolError
from pydantic import Field

from app.mcp.authz import require_identity
from app.mcp.core import tools
from app.mcp.schemas.errors import EventDetail, IssueSummary
from app.services.errors.default import bugsink_client
from app.services.mcp_authz.schemas import McpAuthzRole


async def _require_admin() -> None:
    if (await require_identity()).role is not McpAuthzRole.ADMIN:
        raise ToolError("error tools are available to the administrator only")


@tools.tool(name="list_errors")
async def list_errors(
    *,
    project_slug: Annotated[
        str | None,
        Field(description="Project slug; empty → first/only project."),
    ] = None,
    limit: Annotated[int, Field(ge=1, le=100, description="Max issues.")] = 20,
) -> list[IssueSummary]:
    """Recent error issues from this server's Bugsink, newest-first.

    Each item: {id, type, message, events, last_seen, resolved}. Call
    get_error(id) afterwards to drill into a specific issue's stacktrace.
    Use when user asks about crashes, exceptions, recent errors, or before
    suggesting a fix.
    """
    await _require_admin()
    project_id = await _resolve_project_id(project_slug)
    try:
        body = await bugsink_client.current().list_issues(
            project=project_id, sort="last_seen", order="desc"
        )
    except httpx2.HTTPError as exc:
        raise ToolError(f"bugsink_api_error: {exc!s}") from exc

    return [IssueSummary.model_validate(i) for i in body.get("results", [])[:limit]]


@tools.tool(name="get_error")
async def get_error(
    *,
    issue_id: Annotated[str, Field(description="Issue UUID from list_errors.")],
) -> EventDetail:
    """Full detail for one error issue: latest event with stacktrace + tags.

    Returns {issue_id, event_id, timestamp, stacktrace, platform, level,
    logger, environment, release, transaction, tags}. Use after list_errors
    when drilling into a specific issue.
    """
    await _require_admin()
    try:
        events = await bugsink_client.current().list_events(issue=issue_id, order="desc")
    except httpx2.HTTPError as exc:
        raise ToolError(f"bugsink_api_error: {exc!s}") from exc

    results = events.get("results", [])
    if not results:
        raise ToolError(f"no_events_for_issue: {issue_id}")

    detail = await bugsink_client.current().get_event(results[0]["id"])
    data = detail.get("data") or {}
    return EventDetail(
        issue_id=issue_id,
        event_id=detail["id"],
        timestamp=detail.get("timestamp"),
        stacktrace=detail.get("stacktrace_md", ""),
        platform=data.get("platform"),
        level=data.get("level"),
        logger=data.get("logger"),
        environment=data.get("environment"),
        release=data.get("release"),
        transaction=data.get("transaction"),
        tags=data.get("tags"),
    )


# Per-worker resolved-id cache: project_id у Bugsink стабільний (DB-генерований
# при першому ingest), повторно /projects/ запитувати на кожен tool-call не
# треба. Key=slug (None для дефолтного "first project"). Без TTL — invalidation
# = restart воркера.
_project_id_cache: dict[str | None, int] = {}


async def _resolve_project_id(slug: str | None) -> int:
    if (cached := _project_id_cache.get(slug)) is not None:
        return cached

    try:
        body = await bugsink_client.current().list_projects()
    except httpx2.HTTPError as exc:
        raise ToolError(f"bugsink_api_error: {exc!s}") from exc

    projects = body.get("results", [])
    if not projects:
        raise ToolError("no_bugsink_projects_configured")

    if slug is None:
        pid = int(projects[0]["id"])
    else:
        match = next((p for p in projects if slug in (p.get("slug"), p.get("name"))), None)
        if match is None:
            raise ToolError(f"project_not_found: {slug}")
        pid = int(match["id"])

    _project_id_cache[slug] = pid
    return pid
