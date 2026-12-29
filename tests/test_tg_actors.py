"""`TgActor`: what the sender of an update may do in a shared chat."""

import pytest

from app.models import Chat, ChatSource, User, UserRole
from app.tg.actors import TgActor

OWNER_ID = 1
MEMBER_ID = 2


def _actor(user_id: int, role: UserRole = UserRole.USER) -> TgActor:
    chat = Chat(id=10, user_id=OWNER_ID, source=ChatSource.TELEGRAM, tg_chat_id=-100)
    return TgActor(user=User(id=user_id, role=role, tg_user_id=user_id), chat=chat)


@pytest.mark.parametrize(
    ("actor", "may"),
    [
        (_actor(OWNER_ID), True),
        (_actor(MEMBER_ID), False),
        (_actor(MEMBER_ID, UserRole.ADMIN), True),
    ],
)
def test_only_the_owner_or_an_admin_manages_a_shared_chat(actor, may):
    assert actor.may_manage_chat is may


def test_a_member_acts_as_themselves_not_as_the_owner():
    member = _actor(MEMBER_ID)

    assert member.user.id == MEMBER_ID
    assert not member.owns_chat
