"""Process-wide usage singletons."""

from app.services.cache.default import cache
from app.services.codex_usage.limit import UsageLimits
from app.services.codex_usage.service import CodexUsageService

codex_usage_service = CodexUsageService()
usage_limits = UsageLimits(cache.current)
