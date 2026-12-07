import copy
from datetime import date
from pathlib import Path

import pytest
from anthropic import AuthenticationError
from anthropic.types import StopReason
from fake_chesscom import MONTHS, TODAY, USERNAME, LoadGameWith
from fake_claude import (
    FAKE_API_KEY,
    ReplyWith,
    make_message,
    make_status_error,
    text_block,
)
from fake_engine import EvaluateWith
from httpx2 import Client, codes
from typer.testing import CliRunner

from chess_coach import cli
from chess_coach.cli import app
from chess_coach.engine import (
    MissingStockfishError,
    MoveEvaluation,
    StockfishFailedError,
)
from chess_coach.errors import ChessCoachError
from chess_coach.games import (
    ChesscomUnavailableError,
    Game,
    GameDatabaseError,
    InvalidUsernameError,
    NoRapidGamesError,
    PlayerColour,
    UnknownPlayerError,
    UnreadableGameError,
)


@pytest.mark.usefixtures("api_key", "cli_client")
class TestAsk:
    def test_prints_answer_verbatim(
        self, runner: CliRunner, reply_with: ReplyWith
    ) -> None:
        answer = "[link] [/i] :smile: " + "a" * 100
        reply_with(make_message([text_block(answer)], "end_turn"))

        result = runner.invoke(app, ["ask", "why?"])

        assert result.exit_code == 0
        assert answer + "\n" == result.stdout
        assert not result.stderr

    @pytest.mark.parametrize(
        "empty_value",
        [pytest.param("", id="empty"), pytest.param("    ", id="whitespace")],
    )
    def test_rejects_blank_question(
        self, empty_value: str, reply_with: ReplyWith, runner: CliRunner
    ) -> None:
        reply_with(AssertionError("API should not be called"))

        result = runner.invoke(app, ["ask", empty_value])

        assert isinstance(result.exception, SystemExit)
        assert result.exit_code == 1
        assert "question is empty" in result.stderr

    def test_without_api_key_names_it(
        self, runner: CliRunner, reply_with: ReplyWith, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reply_with(AssertionError("API should not be called"))
        monkeypatch.delenv("ANTHROPIC_API_KEY")

        result = runner.invoke(app, ["ask", "why?"])

        assert isinstance(result.exception, SystemExit)
        assert result.exit_code == 1
        assert "ANTHROPIC_API_KEY is not set" in result.stderr
        assert len(result.stderr.splitlines()) == 1

    @pytest.mark.parametrize(
        "api_key_value",
        [pytest.param("", id="empty"), pytest.param("  ", id="whitespace")],
    )
    def test_with_empty_api_key_names_it(
        self,
        runner: CliRunner,
        monkeypatch: pytest.MonkeyPatch,
        api_key_value: str,
        reply_with: ReplyWith,
    ) -> None:
        reply_with(AssertionError("API should not be called"))
        monkeypatch.setenv("ANTHROPIC_API_KEY", api_key_value)

        result = runner.invoke(app, ["ask", "why?"])

        assert isinstance(result.exception, SystemExit)
        assert result.exit_code == 1
        assert "ANTHROPIC_API_KEY is not set" in result.stderr
        assert len(result.stderr.splitlines()) == 1

    @pytest.mark.parametrize(
        ("stop_reason", "output", "content"),
        [
            pytest.param(
                "max_tokens",
                "cut off",
                "some content",
                id="cut-off",
            ),
            pytest.param("refusal", "declined", "", id="declined"),
        ],
    )
    def test_reports_unfinished_answer(
        self,
        stop_reason: StopReason,
        output: str,
        content: str,
        reply_with: ReplyWith,
        runner: CliRunner,
    ) -> None:
        reply_with(make_message([text_block(content)], stop_reason))

        result = runner.invoke(app, ["ask", "why?"])

        assert result.exit_code == 1
        assert not result.stdout
        assert output in result.stderr

    def test_reports_claude_error(
        self, reply_with: ReplyWith, runner: CliRunner
    ) -> None:
        reply_with(make_status_error(AuthenticationError, codes.UNAUTHORIZED))

        result = runner.invoke(app, ["ask", "why?"])

        assert result.exit_code == 1
        assert "Error: " in result.stderr
        assert "ANTHROPIC_API_KEY" in result.stderr
        assert "Traceback" not in result.stderr
        assert FAKE_API_KEY not in result.stderr
        assert FAKE_API_KEY not in result.stdout

    def test_sends_stripped_question(
        self,
        reply_with: ReplyWith,
        sent_requests: list[dict[str, object]],
        runner: CliRunner,
    ) -> None:
        reply_with(make_message([text_block("Some answer...")], "end_turn"))

        result = runner.invoke(app, ["ask", "  why?  "])

        assert result.exit_code == 0
        assert len(sent_requests) == 1
        assert sent_requests[0]["messages"] == [{"role": "user", "content": "why?"}]

    def test_sends_configured_model(
        self,
        reply_with: ReplyWith,
        sent_requests: list[dict[str, object]],
        runner: CliRunner,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        sonnet = "claude-sonnet-5-5"
        reply_with(make_message([text_block("Some answer...")], "end_turn"))

        monkeypatch.setenv("CLAUDE_MODEL", sonnet)

        result = runner.invoke(app, ["ask", "why?"])

        assert result.exit_code == 0
        assert len(sent_requests) == 1
        assert sent_requests[0]["model"] == sonnet


@pytest.mark.usefixtures("api_key")
class TestExplain:
    @pytest.mark.parametrize(
        ("player_colour", "first_move"),
        [(PlayerColour.WHITE, "1. e4"), (PlayerColour.BLACK, "1...e5")],
    )
    def test_prints_the_latest_game(
        self,
        load_game_with: LoadGameWith,
        game: Game,
        runner: CliRunner,
        player_colour: PlayerColour,
        first_move: str,
    ) -> None:
        load_game_with(copy.replace(game, colour=player_colour))

        result = runner.invoke(app, ["explain", USERNAME])

        assert result.exit_code == 0
        assert (
            f"Latest rapid game: 2026-12-02 · vs bob · {player_colour.capitalize()} · Win\n"
            in result.stdout
        )
        assert first_move in result.stdout
        assert not result.stderr

    def test_prints_win_chances_and_change(
        self,
        load_game_with: LoadGameWith,
        game: Game,
        evaluate_with: EvaluateWith,
        runner: CliRunner,
    ) -> None:
        load_game_with(game)
        evaluate_with(
            [
                MoveEvaluation(
                    move_number=1,
                    san="e4",
                    win_chance_before=0.4,
                    win_chance_after=0.55,
                ),
                MoveEvaluation(
                    move_number=2,
                    san="Nf3",
                    win_chance_before=0.6,
                    win_chance_after=0.48,
                ),
                MoveEvaluation(
                    move_number=3,
                    san="Bb5",
                    win_chance_before=0.5,
                    win_chance_after=0.5,
                ),
            ]
        )

        result = runner.invoke(app, ["explain", USERNAME])

        assert result.exit_code == 0
        assert not result.stderr

        assert [line.split() for line in result.stdout.splitlines()[-3:]] == [
            ["1.", "e4", "40%", "55%", "+15"],
            ["2.", "Nf3", "60%", "48%", "-12"],
            ["3.", "Bb5", "50%", "50%", "0"],
        ]

    @pytest.mark.parametrize(
        "chess_coach_error",
        [
            pytest.param(InvalidUsernameError(USERNAME), id="invalid-username"),
            pytest.param(UnknownPlayerError(USERNAME), id="unknown-player"),
            pytest.param(ChesscomUnavailableError(), id="chesscom-unavailable"),
            pytest.param(GameDatabaseError(Path("games.db")), id="database-unusable"),
            pytest.param(NoRapidGamesError(USERNAME, MONTHS), id="no-rapid-games"),
            pytest.param(
                UnreadableGameError(TODAY.isoformat(), "its PGN has no EndTime header"),
                id="missing-end-time",
            ),
        ],
    )
    def test_reports_coach_errors(
        self,
        load_game_with: LoadGameWith,
        runner: CliRunner,
        chess_coach_error: ChessCoachError,
    ) -> None:
        load_game_with(chess_coach_error)

        result = runner.invoke(app, ["explain", USERNAME])

        assert result.exit_code == 1
        assert "Error:" in result.stderr
        assert str(chess_coach_error) in result.stderr
        assert len(result.stderr.splitlines()) == 1
        assert not result.stdout

    def test_passes_settings_to_loader(
        self,
        monkeypatch: pytest.MonkeyPatch,
        runner: CliRunner,
        tmp_path: Path,
        game: Game,
    ) -> None:
        db_path = tmp_path / "test.db"
        sync_months = 7
        calls = []

        monkeypatch.setenv("CHESS_COACH_DB_PATH", str(db_path))
        monkeypatch.setenv("CHESS_COACH_SYNC_MONTHS", str(sync_months))
        monkeypatch.setattr(cli, "_today_utc", lambda: TODAY)

        def fake_load(
            http_client: Client, db_path: Path, username: str, months: int, today: date
        ) -> Game:
            calls.append(
                {
                    "db_path": db_path,
                    "username": username,
                    "months": months,
                    "today": today,
                }
            )
            return game

        monkeypatch.setattr(cli, "load_latest_rapid_game", fake_load)

        result = runner.invoke(app, ["explain", USERNAME.capitalize()])
        assert result.exit_code == 0
        assert len(calls) == 1
        assert calls[0]["db_path"] == db_path
        assert calls[0]["username"] == USERNAME.capitalize()
        assert calls[0]["months"] == sync_months
        assert calls[0]["today"] == TODAY

    @pytest.mark.parametrize("error", [MissingStockfishError(), StockfishFailedError()])
    def test_reports_stockfish_errors(
        self,
        error: ChessCoachError,
        load_game_with: LoadGameWith,
        game: Game,
        runner: CliRunner,
        evaluate_with: EvaluateWith,
    ) -> None:
        load_game_with(game)
        evaluate_with(error)

        result = runner.invoke(app, ["explain", USERNAME])

        assert result.exit_code == 1
        assert "Error:" in result.stderr
        assert str(error) in result.stderr
        assert len(result.stderr.splitlines()) == 1
