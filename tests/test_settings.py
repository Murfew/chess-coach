from pathlib import Path

import pytest
from fake_claude import FAKE_API_KEY
from pydantic import ValidationError

from chess_coach.games import DB_PATH
from chess_coach.settings import Settings

pytestmark = pytest.mark.usefixtures("api_key")


def test_missing_api_key_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY")

    with pytest.raises(ValidationError):
        Settings()


def test_blank_api_key_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", " ")

    with pytest.raises(ValidationError):
        Settings()


def test_api_key_hidden_in_repr_and_str() -> None:
    settings = Settings()

    assert FAKE_API_KEY not in repr(settings)
    assert FAKE_API_KEY not in str(settings)


def test_claude_model_defaults_to_haiku() -> None:
    settings = Settings()

    assert settings.claude_model == "claude-haiku-5-5"


def test_blank_claude_model_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_MODEL", " ")

    with pytest.raises(ValidationError):
        Settings()


def test_claude_model_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    sonnet_5_5 = "claude-sonnet-5-5"
    monkeypatch.setenv("CLAUDE_MODEL", sonnet_5_5)

    settings = Settings()

    assert settings.claude_model == sonnet_5_5


def test_db_path_defaults_to_chesscom_fetch_database() -> None:
    settings = Settings()

    assert settings.db_path == DB_PATH


def test_db_path_read_from_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CHESS_COACH_DB_PATH", str(tmp_path))

    settings = Settings()

    assert settings.db_path == tmp_path


def test_sync_months_defaults_to_3() -> None:
    settings = Settings()

    assert settings.sync_months == 3


def test_sync_months_rejects_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHESS_COACH_SYNC_MONTHS", "0")

    with pytest.raises(ValidationError):
        Settings()


def test_loads_dotenv_with_unknown_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    unknown_key = "UNKNOWN_KEY"
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"ANTHROPIC_API_KEY={FAKE_API_KEY}\n{unknown_key}=should_be_ignored\n"
    )

    settings = Settings(_env_file=env_file)

    assert settings.anthropic_api_key.get_secret_value() == FAKE_API_KEY


def test_ignores_unprefixed_game_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DB_PATH", str(tmp_path))
    monkeypatch.setenv("SYNC_MONTHS", "10")

    settings = Settings()

    assert settings.db_path == DB_PATH
    assert settings.sync_months == 3
