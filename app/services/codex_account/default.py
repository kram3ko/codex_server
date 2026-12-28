from app.config import settings
from app.services.codex.codex_remote import one_shot_client
from app.services.codex_account.service import CodexAccounts
from app.services.codex_usage.poller import publish_for

codex_accounts = CodexAccounts(one_shot_client, settings.CODEX_LOGIN_SECONDS, publish_for)
