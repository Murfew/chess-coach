import copy
from datetime import date
from itertools import starmap
from pathlib import Path

import pytest
from anthropic import AuthenticationError
from anthropic.types import StopReason
from chess.engine import Cp, Mate, Score
from fake_chesscom import MONTHS, TODAY, USERNAME, LoadGameWith
from fake_claude import (
    FAKE_API_KEY,
    ReplyWith,
    make_message,
    make_status_error,
    text_block,
)
from fake_engine import EvaluateWith, MakeEval
from httpx2 import Client, codes
from typer.testing import CliRunner

from chess_coach import cli
from chess_coach.cli import _format_line, _format_score, app
from chess_coach.engine import (
    MissingStockfishError,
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
        "player_colour",
        [PlayerColour.WHITE, PlayerColour.BLACK],
    )
    def test_prints_the_latest_game(
        self,
        load_game_with: LoadGameWith,
        game: Game,
        runner: CliRunner,
        player_colour: PlayerColour,
    ) -> None:
        load_game_with(copy.replace(game, colour=player_colour))

        result = runner.invoke(app, ["explain", USERNAME])

        assert result.exit_code == 0
        assert (
            f"Latest rapid game: 2026-12-02 · vs bob · {player_colour.capitalize()} · Win\n"
            in result.stdout
        )
        assert "No mistakes" in result.stdout
        assert not result.stderr

    @pytest.mark.parametrize(
        ("number_mistakes", "expected_title"),
        [
            pytest.param(1, "Your biggest mistake", id="one-mistake"),
            pytest.param(3, "Your 3 biggest mistakes", id="multiple-mistakes"),
        ],
    )
    def test_prints_the_biggest_mistakes(
        self,
        number_mistakes: int,
        expected_title: str,
        load_game_with: LoadGameWith,
        game: Game,
        evaluate_with: EvaluateWith,
        runner: CliRunner,
        make_eval: MakeEval,
    ) -> None:
        evals = [(0.6, 0.3), (0.5, 0.4), (0.6, 0.4)]

        load_game_with(game)
        evaluate_with(list(starmap(make_eval, evals[:number_mistakes])))

        result = runner.invoke(app, ["explain", USERNAME])

        assert result.exit_code == 0
        assert not result.stderr
        assert expected_title in result.stdout
        assert "1  1. e4?   -30% win chance" in result.stdout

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


class TestFormatScore:
    @pytest.mark.parametrize(
        ("score", "expected_text"),
        [
            (Cp(60), "+0.6"),
            (Cp(-320), "-3.2"),
            (Cp(0), "+0.0"),
            (Mate(3), "M3"),
            (Mate(-3), "-M3"),
        ],
    )
    def test_format_score(self, score: Score, expected_text: str) -> None:
        assert _format_score(score) == expected_text


class TestFormatLine:
    @pytest.mark.parametrize(
        ("moves", "starting_move_number", "white_first", "expected_text"),
        [
            (
                ("Nd5", "Qd8", "Bf4", "Nf6", "O-O", "Be7"),
                14,
                True,
                "14. Nd5 Qd8 15. Bf4 Nf6 16. O-O Be7",
            ),
            (
                ("Rb8", "Qa6", "Rxb2", "Bd3", "Kh1"),
                14,
                False,
                "14... Rb8 15. Qa6 Rxb2 16. Bd3 Kh1",
            ),
            (("e4",), 1, True, "1. e4"),
        ],
    )
    def test_format_line(
        self,
        moves: tuple[str, ...],
        starting_move_number: int,
        white_first: bool,
        expected_text: str,
    ) -> None:
        assert (
            _format_line(moves, starting_move_number, white_first, "default").plain
            == expected_text
        )
