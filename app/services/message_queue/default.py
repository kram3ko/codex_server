from app.config import settings
from app.services.message_queue.service import MessageQueueService

message_queue = MessageQueueService(max_per_chat=settings.MESSAGE_QUEUE_MAX_PER_CHAT)
