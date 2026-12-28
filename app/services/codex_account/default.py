from app.config import settings
from app.services.codex.codex_remote import one_shot_client
from app.services.codex.sidecar import SidecarName
from app.services.codex_account.service import CodexAccounts
from app.services.codex_usage.default import usage_limits
from app.services.codex_usage.poller import publish_for


async def _account_changed(sidecar: SidecarName) -> None:
    await usage_limits.clear(sidecar)
    await publish_for(sidecar)


codex_accounts = CodexAccounts(one_shot_client, settings.CODEX_LOGIN_SECONDS, _account_changed)
