from app.config import settings
from app.services.cache.default import cache
from app.services.codex.codex_remote import one_shot_client
from app.services.codex.sidecar import SidecarName
from app.services.codex_account.service import CodexAccounts
from app.services.codex_usage.poller import forget_account


async def _signed_in(sidecar: SidecarName) -> None:
    await forget_account(sidecar, lift_limit=True)


async def _signed_out(sidecar: SidecarName) -> None:
    await forget_account(sidecar, lift_limit=False)


codex_accounts = CodexAccounts(
    one_shot_client, cache.current, settings.CODEX_LOGIN_SECONDS, _signed_in, _signed_out
)
