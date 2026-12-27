"""Session token subjects for web accounts and Telegram users."""

from app.services.auth.subject import telegram_id_of, telegram_subject


def test_a_telegram_subject_reads_back_as_its_id() -> None:
    assert telegram_id_of(telegram_subject(12345)) == 12345


def test_an_email_subject_names_no_telegram_user() -> None:
    assert telegram_id_of("owner@example.com") is None
