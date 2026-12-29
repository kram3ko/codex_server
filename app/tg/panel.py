from urllib.parse import urlsplit

from app.config import settings


def panel_url() -> str | None:
    """The panel is served from the host the webhook points at."""
    webhook = urlsplit(settings.TG_WEBHOOK_URL)
    if not webhook.scheme or not webhook.netloc:
        return None
    return f"{webhook.scheme}://{webhook.netloc}/"
