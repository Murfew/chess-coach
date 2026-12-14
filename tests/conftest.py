import io
import itertools
from collections.abc import Iterator
from pathlib import Path

import chess.engine
import chess.pgn
import pytest
from anthropic import Anthropic
from anthropic.types import Message
from chess.engine import Cp
from chesscom_fetch.database import GameRow, get_connection, init_db
from chesscom_fetch.domain import TimeClass
from chesscom_fetch.sync_store import add_games
from fake_chesscom import TODAY, USERNAME, FakeChesscom, LoadGameWith, StorePgn, utc
from fake_claude import FAKE_API_KEY, ReplyWith
from fake_engine import GAME_PGN, EvaluateWith, FakeEngine, MakeEval
from typer.testing import CliRunner

from chess_coach import cli
from chess_coach.engine import FactSheet, MoveEvaluation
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
def store_pgn(db_path: Path) -> StorePgn:
    """Store a rapid White win for `USERNAME` on `TODAY` with the given PGN."""

    # Sync rejects unreadable PGN, so a bad one can only reach the database directly.
    def store(pgn: str) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        init_db(db_path)
        row = GameRow(
            url="https://www.chess.com/game/live/1",
            username=USERNAME,
            end_date=TODAY.isoformat(),
            time_class=TimeClass.RAPID,
            rated=True,
            colour=PlayerColour.WHITE,
            result=GameResult.WIN,
            white_rating=1500,
            black_rating=1500,
            move_count=0,
            pgn=pgn,
            fetch_date=TODAY.isoformat(),
        )
        with get_connection(db_path) as conn:
            add_games(conn, [row])

    return store


@pytest.fixture
def game() -> Game:
    """A White win against "bob" on `TODAY`, with the six plies of `GAME_PGN`."""
    parsed_pgn = chess.pgn.read_game(io.StringIO(GAME_PGN))
    assert parsed_pgn is not None
    return Game(
        ended_at=utc(TODAY),
        opponent="bob",
        colour=PlayerColour.WHITE,
        result=GameResult.WIN,
        moves=tuple(parsed_pgn.mainline_moves()),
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
def evaluate_with(monkeypatch: pytest.MonkeyPatch) -> EvaluateWith:
    """Make the CLI's game evaluator return the given evaluations or raise the error."""

    def set_outcome(outcome: list[MoveEvaluation] | Exception) -> None:
        def fake_evaluate(*args: object, **kwargs: object) -> list[MoveEvaluation]:
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        # cli imported the evaluator by name, so the patch must target cli's copy.
        monkeypatch.setattr(cli, "evaluate_game", fake_evaluate)

    return set_outcome


@pytest.fixture
def make_eval() -> MakeEval:
    """Build a player's move from their win chance before and after it."""
    # Each move gets the next move number, so two moves with the same win
    # chances still compare unequal and a tie test can tell them apart.
    move_numbers = itertools.count(1)

    def build(before: float, after: float) -> MoveEvaluation:
        move_number = next(move_numbers)
        return MoveEvaluation(
            move_number=move_number,
            san="e4",
            win_chance_before=before,
            win_chance_after=after,
            fact_sheet=FactSheet(
                move_number=move_number,
                move_played="e4",
                score_before=Cp(0),
                score_after=Cp(-100),
                best_line=("d4", "d5"),
                opponent_best_line=("e5",),
            ),
        )

    return build
