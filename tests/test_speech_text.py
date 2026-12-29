"""`speech_parts`: markdown read as sentences a synthesizer can speak."""

from app.services.tts.speech_text import speech_parts

_ROOMY = 10_000


def speech_text(markdown: str) -> str:
    return " ".join(speech_parts(markdown, _ROOMY))


def test_markup_code_and_links_are_not_read_out() -> None:
    spoken = speech_text(
        "# Title\n\n**bold** *italic* `code` ~~strike~~ [link](https://x.com)\n\n```py\nx=1\n```"
    )

    assert spoken == "Title. bold italic code strike link."


def test_every_line_list_item_and_table_row_is_a_sentence() -> None:
    spoken = speech_text(
        "Проверил `develop`\n\n"
        "| Приоритет | Проблема |\n|---|---|\n"
        "| P1 | Очередь зависает |\n| P2 | Микрофон активен |\n\n"
        "- первое\n- второе!\n"
    )

    assert spoken == (
        "Проверил develop. Приоритет, Проблема. P1, Очередь зависает. "
        "P2, Микрофон активен. первое. второе!"
    )


def test_a_sentence_too_long_is_broken_at_a_comma() -> None:
    clause = "слово " * 30
    spoken = speech_text(f"{clause.strip()}, {clause.strip()}")

    assert all(len(sentence) <= 221 for sentence in spoken.split(". "))
    assert spoken.count(".") >= 2


def test_nothing_to_speak_is_empty() -> None:
    assert speech_text("```\ncode only\n```") == ""
    assert speech_text("   ") == ""


def test_sentences_glued_together_are_parted() -> None:
    assert speech_text("Сверю ветку.Тесты прошли.Done") == "Сверю ветку. Тесты прошли. Done."


def test_a_long_reply_is_parted_at_sentences_and_keeps_every_word() -> None:
    sentences = [f"Предложение номер {n} про очередь и голос." for n in range(200)]

    parts = speech_parts(" ".join(sentences), 1000)

    assert len(parts) > 1
    assert all(len(part.encode()) <= 1000 for part in parts)
    assert " ".join(parts) == " ".join(sentences)
