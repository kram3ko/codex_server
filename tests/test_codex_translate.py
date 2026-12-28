from app.services.codex.error_codes import CodexErrorCode
from app.services.codex.events import (
    AgentQuestion,
    CodexItem,
    CodexNotif,
    DiffEvent,
    DoneEvent,
    ErrorEvent,
    NoticeEvent,
    NoticeKind,
    OutputEvent,
    PlanEvent,
    PlanStep,
    PlanStepStatus,
    QuestionEvent,
    ReasoningEvent,
    TokenEvent,
    translate_notification,
)
from app.services.codex.events.translate import DIFF_MAX_CHARS, REASONING_PARAGRAPH
from app.services.codex.transport import Notification

_translate = translate_notification


def test_failed_turn_preserves_error() -> None:
    detail = "The model is not supported when using Codex with a ChatGPT account."
    note = Notification(
        method=CodexNotif.TURN_COMPLETED,
        params={"turn": {"status": "failed", "error": {"message": detail}}},
    )
    assert _translate(note, "") == ErrorEvent(code=CodexErrorCode.CODEX_ERROR, detail=detail)


def test_a_turn_refused_for_the_spent_limit_says_so() -> None:
    detail = "You've hit your usage limit."
    note = Notification(
        method=CodexNotif.TURN_COMPLETED,
        params={
            "turn": {
                "status": "failed",
                "error": {"message": detail, "codexErrorInfo": "usageLimitExceeded"},
            }
        },
    )
    assert _translate(note, "") == ErrorEvent(code=CodexErrorCode.USAGE_LIMIT, detail=detail)


def test_failed_turn_without_details_is_not_success() -> None:
    note = Notification(method=CodexNotif.TURN_COMPLETED, params={"turn": {"status": "failed"}})
    assert isinstance(_translate(note, "partial"), ErrorEvent)


def test_completed_turn_keeps_accumulated_text() -> None:
    note = Notification(
        method=CodexNotif.TURN_COMPLETED,
        params={"turn": {"status": "completed", "error": None}},
    )
    assert _translate(note, "answer") == DoneEvent(final_text="answer")


def _agent_msg_completed(text: str) -> Notification:
    return Notification(
        method=CodexNotif.ITEM_COMPLETED,
        params={"item": {"type": CodexItem.AGENT_MESSAGE, "text": text}},
        turn_id=None,
    )


def test_translate_skips_completed_agent_message_already_seen_in_deltas() -> None:
    assert _translate(_agent_msg_completed("привет"), "привет") is None


def test_translate_uses_completed_agent_message_when_no_deltas_seen() -> None:
    assert _translate(_agent_msg_completed("привет"), "") == TokenEvent(delta="привет")


def test_translate_only_adds_missing_suffix_from_completed_agent_message() -> None:
    assert _translate(_agent_msg_completed("привет мир"), "привет") == TokenEvent(delta=" мир")


def test_translate_drops_divergent_agent_message_no_doubling() -> None:
    # Колишня бомба: streamed text і final розійшлись (whitespace, token-rewrite)
    # → раніше дамп повного `text` поверх accumulated дублював відповідь у тій
    # самій бульбашці. Тепер None — авторитет на DoneEvent.final_text (в БД).
    assert _translate(_agent_msg_completed("Совсем другой ответ"), "Стрімилось щось одне") is None


def test_reasoning_summary_streams_as_reasoning() -> None:
    note = Notification(
        method=CodexNotif.REASONING_SUMMARY_DELTA,
        params={"delta": "Comparing sizes", "summaryIndex": 0},
    )
    assert _translate(note, "") == ReasoningEvent(delta="Comparing sizes")


def test_a_later_reasoning_part_opens_a_paragraph() -> None:
    first = Notification(method=CodexNotif.REASONING_SUMMARY_PART, params={"summaryIndex": 0})
    later = Notification(method=CodexNotif.REASONING_SUMMARY_PART, params={"summaryIndex": 1})
    assert _translate(first, "") is None
    assert _translate(later, "") == ReasoningEvent(delta=REASONING_PARAGRAPH)


def test_command_output_streams_as_output() -> None:
    note = Notification(
        method=CodexNotif.COMMAND_OUTPUT_DELTA, params={"delta": "line 2\n", "itemId": "exec-1"}
    )
    assert _translate(note, "") == OutputEvent(delta="line 2\n", command_id="exec-1")


def test_plan_update_carries_every_step() -> None:
    note = Notification(
        method=CodexNotif.PLAN_UPDATED,
        params={
            "explanation": None,
            "plan": [
                {"step": "Compare numbers", "status": "completed"},
                {"step": "Run the loop", "status": "inProgress"},
            ],
        },
    )
    assert _translate(note, "") == PlanEvent(
        steps=(
            PlanStep(step="Compare numbers", status=PlanStepStatus.COMPLETED),
            PlanStep(step="Run the loop", status=PlanStepStatus.IN_PROGRESS),
        )
    )


def test_a_diff_past_the_limit_is_cut_and_marked() -> None:
    small = Notification(method=CodexNotif.DIFF_UPDATED, params={"diff": "+hello\n"})
    huge = Notification(method=CodexNotif.DIFF_UPDATED, params={"diff": "x" * (DIFF_MAX_CHARS + 1)})
    assert _translate(small, "") == DiffEvent(diff="+hello\n")
    cut = _translate(huge, "")
    assert isinstance(cut, DiffEvent)
    assert cut.truncated and len(cut.diff) == DIFF_MAX_CHARS


def test_a_question_to_the_user_shows_up_when_its_message_starts() -> None:
    item = {
        "type": CodexItem.AGENT_MESSAGE,
        "id": "m1",
        "text": "Do you prefer red or blue?",
        "delivery": "async",
        "questions": [{"title": "Do you prefer red or blue?", "options": ["Red", "Blue"]}],
    }
    note = Notification(method=CodexNotif.ITEM_STARTED, params={"item": item, "turnId": "t"})

    assert _translate(note, "") == QuestionEvent(
        questions=(AgentQuestion(title="Do you prefer red or blue?", options=("Red", "Blue")),)
    )


def test_a_plain_agent_message_start_adds_nothing() -> None:
    item = {"type": CodexItem.AGENT_MESSAGE, "id": "m1", "text": ""}
    note = Notification(method=CodexNotif.ITEM_STARTED, params={"item": item, "turnId": "t"})

    assert _translate(note, "") is None


def test_a_compaction_shows_up_once_it_is_done() -> None:
    item = {"type": CodexItem.CONTEXT_COMPACTION, "id": "c1"}
    started = Notification(method=CodexNotif.ITEM_STARTED, params={"item": item})
    completed = Notification(method=CodexNotif.ITEM_COMPLETED, params={"item": item})

    assert _translate(started, "") is None
    assert _translate(completed, "") == NoticeEvent(kind=NoticeKind.COMPACTED)


def test_a_rerouted_turn_names_both_models() -> None:
    note = Notification(
        method=CodexNotif.MODEL_REROUTED,
        params={
            "threadId": "t1",
            "turnId": "u1",
            "fromModel": "gpt-5.5",
            "toModel": "gpt-5.5-mini",
            "reason": "highRiskCyberActivity",
        },
    )
    assert _translate(note, "") == NoticeEvent(
        kind=NoticeKind.REROUTED, text="gpt-5.5 → gpt-5.5-mini"
    )


def test_a_warning_passes_its_message_on() -> None:
    note = Notification(
        method=CodexNotif.WARNING, params={"message": "Sandbox is off", "threadId": "t1"}
    )
    assert _translate(note, "") == NoticeEvent(kind=NoticeKind.WARNING, text="Sandbox is off")
