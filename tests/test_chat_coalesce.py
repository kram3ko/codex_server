"""`DeltaCoalescer` — streamed pieces of one kind leave together, in order."""

from app.services.turns.coalesce import DeltaCoalescer, DeltaKind


def test_pieces_of_one_kind_wait_until_the_limit() -> None:
    coalescer = DeltaCoalescer(limit_bytes=8)

    assert coalescer.add(DeltaKind.REASONING, "Comp") == []
    ready = coalescer.add(DeltaKind.REASONING, "aring")

    assert [event.reasoning.delta for event in ready] == ["Comparing"]
    assert coalescer.flush() is None


def test_another_kind_sends_what_was_held_first() -> None:
    coalescer = DeltaCoalescer(limit_bytes=1024)
    coalescer.add(DeltaKind.REASONING, "Thinking")

    ready = coalescer.add(DeltaKind.TOKEN, "Answer")

    assert [event.WhichOneof("kind") for event in ready] == ["reasoning"]
    held = coalescer.flush()
    assert held is not None and held.token.delta == "Answer"


def test_without_a_limit_every_piece_goes_at_once() -> None:
    coalescer = DeltaCoalescer(limit_bytes=0)

    ready = coalescer.add(DeltaKind.TOKEN, "a")

    assert [event.token.delta for event in ready] == ["a"]
