from collections.abc import Iterator
from pathlib import Path

import chess.engine
import pytest
from anthropic import Anthropic
from anthropic.types import Message
from fake_chesscom import TODAY, FakeChesscom, LoadGameWith, utc
from fake_claude import FAKE_API_KEY, ReplyWith
from fake_engine import GAME_PGN, FakeEngine
from typer.testing import CliRunner

from chess_coach import cli
from chess_coach.games import Game, GameResult, PlayerColour
from chess_coach.settings import Settings


def _settings_env_names() -> set[str]:
    """Return the environment variable names `Settings` reads."""
    prefix = Settings.model_config.get("env_prefix", "")
    names = set()
    for name, field in Settings.model_fields.items():
        alias = field.validation_alias
        names.add(alias if isinstance(alias, str) else f"{prefix}{name}")
    return {name.upper() for name in names}


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep the real environment and `.env` out of every test."""
    # The SDK reads ANTHROPIC_AUTH_TOKEN itself; Settings doesn't declare it.
    for name in _settings_env_names() | {"ANTHROPIC_AUTH_TOKEN"}:
        monkeypatch.delenv(name, raising=False)
    # Settings reads `.env` from the working directory, so run somewhere empty.
    monkeypatch.chdir(tmp_path)


@pytest.fixture
def client() -> Anthropic:
    """A real client with a dummy key; tests replace its `create`."""
    return Anthropic(api_key=FAKE_API_KEY, max_retries=0)


@pytest.fixture
def sent_requests() -> list[dict[str, object]]:
    """The keyword arguments of each `create` call, in order."""
    return []


@pytest.fixture
def reply_with(
    client: Anthropic,
    monkeypatch: pytest.MonkeyPatch,
    sent_requests: list[dict[str, object]],
) -> ReplyWith:
    """Make `client.messages.create` return the given message or raise."""

    def set_reply(reply: Message | Exception) -> None:
        def fake_create(**kwargs: object) -> Message:
            sent_requests.append(kwargs)
            if isinstance(reply, Exception):
                raise reply
            return reply

        monkeypatch.setattr(client.messages, "create", fake_create)

    return set_reply


@pytest.fixture
def runner() -> CliRunner:
    """A runner that keeps `result.stdout` and `result.stderr` separate."""
    return CliRunner()


@pytest.fixture
def api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set a dummy `ANTHROPIC_API_KEY` so settings load."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", FAKE_API_KEY)


@pytest.fixture
def cli_client(client: Anthropic, monkeypatch: pytest.MonkeyPatch) -> Anthropic:
    """Make the CLI use the `client` fixture, so `reply_with` sets its reply."""
    # cli imported build_client by name, so the patch must target cli's copy.
    monkeypatch.setattr(cli, "build_client", lambda api_key: client)
    return client


@pytest.fixture
def chesscom() -> Iterator[FakeChesscom]:
    """A fake Chess.com with no games; tests add games or set a failure."""
    fake = FakeChesscom()
    yield fake
    fake.client.close()


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """A database path in a folder that doesn't exist yet."""
    return tmp_path / "data" / "games.db"


@pytest.fixture
def game() -> Game:
    """A White win against "bob" on `TODAY`, with the six plies of `GAME_PGN`."""
    return Game(
        ended_at=utc(TODAY),
        opponent="bob",
        colour=PlayerColour.WHITE,
        result=GameResult.WIN,
        pgn=GAME_PGN,
    )


@pytest.fixture
def load_game_with(monkeypatch: pytest.MonkeyPatch) -> LoadGameWith:
    """Make the CLI's game loader return the given game or raise the error."""

    def set_outcome(outcome: Game | Exception) -> None:
        def fake_load(*args: object, **kwargs: object) -> Game:
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        # cli imported the loader by name, so the patch must target cli's copy.
        monkeypatch.setattr(cli, "load_latest_rapid_game", fake_load)

    return set_outcome


@pytest.fixture(autouse=True)
def engine(monkeypatch: pytest.MonkeyPatch) -> FakeEngine:
    """Replace Stockfish in every test, so none needs it installed or starts it."""
    fake = FakeEngine()
    monkeypatch.setattr(
        chess.engine.SimpleEngine, "popen_uci", lambda *args, **kwargs: fake
    )
    return fake


@pytest.fixture
def missing_stockfish(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make starting Stockfish fail as it does when it isn't on the PATH."""

    def fail(*args: object, **kwargs: object) -> None:
        raise FileNotFoundError(2, "No such file or directory", "stockfish")

    monkeypatch.setattr(chess.engine.SimpleEngine, "popen_uci", fail)
