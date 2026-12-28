from app.config import settings
from app.services.generated_images.service import GeneratedImages
from app.utils.paths import GENERATED_IMAGES_DIR

generated_images = GeneratedImages(GENERATED_IMAGES_DIR, lambda: settings.JWT_SECRET)
