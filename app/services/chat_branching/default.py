from app.db.base import SessionLocal
from app.services.chat_branching.service import ChatBranching
from app.services.chats.default import chat_service
from app.services.codex.codex_remote import one_shot_client
from app.services.turns.default import turn_service
from app.services.voice_calls.default import call_lock

chat_branching = ChatBranching(SessionLocal, one_shot_client, chat_service, turn_service, call_lock)
