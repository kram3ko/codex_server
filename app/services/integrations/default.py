from app.config import settings
from app.services.cache.default import cache
from app.services.integrations.crypto import SecretCipher
from app.services.integrations.service import IntegrationService
from app.services.signals import Signal

integration_service = IntegrationService(SecretCipher(settings.INTEGRATIONS_KEY_FILE))
# Every server process applies saved integrations (bot, SSH keys, tokens) on this.
integration_changes = Signal(cache.current, "integrations:changed")
