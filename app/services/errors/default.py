"""BugsinkClient per event loop: its HTTP connections belong to the loop that opened them."""

from app.config import settings
from app.services.errors.bugsink_client import BugsinkClient
from app.utils.loop_scoped import LoopScoped


def _build() -> BugsinkClient:
    return BugsinkClient(
        base_url=settings.BUGSINK_INTERNAL_URL,
        auth_token=settings.BUGSINK_AUTH_TOKEN,
    )


bugsink_client = LoopScoped(_build)
