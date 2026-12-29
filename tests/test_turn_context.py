"""`TurnContext`: what a message carries besides text and files, as stored meta."""

from app.services.codex.review import ReviewKind, ReviewTarget
from app.services.turns.launch import Quote, TurnContext


def test_a_quote_review_and_origin_survive_the_queue():
    context = TurnContext(
        review=ReviewTarget(kind=ReviewKind.COMMIT, sha="3eb5ebec9"),
        quote=Quote(text="earlier reply", source_message_id=19),
        origin_message_id=20,
    )

    assert TurnContext.from_meta(context.to_meta()) == context


def test_a_plain_message_has_no_context():
    assert TurnContext().to_meta() == {}
    assert TurnContext.from_meta({}) == TurnContext()
    assert TurnContext.from_meta(None) == TurnContext()
