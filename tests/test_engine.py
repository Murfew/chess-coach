import copy

import chess
import chess.engine
import pytest
from chess.engine import (
    Cp,
    EngineError,
    EngineTerminatedError,
    InfoDict,
    Limit,
    Mate,
    PovScore,
)
from fake_engine import FakeEngine

from chess_coach.engine import (
    FactSheet,
    MissingStockfishError,
    StockfishFailedError,
    _build_fact_sheet,
    evaluate_game,
    win_chance,
)
from chess_coach.errors import ChessCoachError
from chess_coach.games import Game, PlayerColour


class TestEvaluateGame:
    NODE_LIMIT = 10

    @pytest.mark.parametrize(
        ("player_colour", "entries"),
        [
            pytest.param(
                PlayerColour.WHITE,
                [(1, "e4", 0, 1), (2, "Nf3", 2, 3), (3, "Bb5", 4, 5)],
                id="white",
            ),
            pytest.param(
                PlayerColour.BLACK,
                [(1, "e5", 1, 2), (2, "Nc6", 3, 4), (3, "a6", 5, 6)],
                id="black",
            ),
        ],
    )
    def test_evaluates_the_players_moves(
        self,
        player_colour: PlayerColour,
        entries: list[tuple[int, str, int, int]],
        engine: FakeEngine,
        game: Game,
    ) -> None:
        scores = [
            PovScore(Cp(968), chess.WHITE),
            PovScore(Cp(984), chess.WHITE),
            PovScore(Cp(416), chess.WHITE),
            PovScore(Cp(-426), chess.WHITE),
            PovScore(Cp(-304), chess.WHITE),
            PovScore(Cp(290), chess.WHITE),
            PovScore(Cp(-986), chess.WHITE),
        ]
        engine.scores.extend(scores)

        evals = evaluate_game(copy.replace(game, colour=player_colour), self.NODE_LIMIT)

        for move_eval, entry in zip(evals, entries, strict=True):
            move_number, san, index_score_before, index_score_after = entry

            assert move_eval.move_number == move_number
            assert move_eval.san == san
            assert move_eval.win_chance_before == win_chance(
                scores[index_score_before], player_colour
            )
            assert move_eval.win_chance_after == win_chance(
                scores[index_score_after], player_colour
            )

    def test_configures_the_engine(self, engine: FakeEngine, game: Game) -> None:
        evaluate_game(game, self.NODE_LIMIT)

        assert engine.options["Threads"] == 1
        assert all(limit == Limit(nodes=self.NODE_LIMIT) for limit in engine.limits)

    @pytest.mark.parametrize(
        "error_from_call",
        [pytest.param(1, id="first-position"), pytest.param(4, id="mid-game")],
    )
    def test_closes_the_engine_when_analysis_fails(
        self, error_from_call: int, engine: FakeEngine, game: Game
    ) -> None:
        engine.error = EngineTerminatedError("...")
        engine.error_from_call = error_from_call

        with pytest.raises(StockfishFailedError):
            evaluate_game(game, self.NODE_LIMIT)

        assert engine.closed
        assert len(engine.analysed) == error_from_call - 1

    @pytest.mark.parametrize(
        ("startup_error", "expected_error"),
        [
            pytest.param(FileNotFoundError, MissingStockfishError, id="not-found"),
            pytest.param(OSError, StockfishFailedError, id="os-error"),
            pytest.param(EngineError, StockfishFailedError, id="not-uci"),
        ],
    )
    def test_failing_to_start_raises(
        self,
        startup_error: type[Exception],
        expected_error: type[ChessCoachError],
        monkeypatch: pytest.MonkeyPatch,
        game: Game,
    ) -> None:
        def fail(*args: object, **kwargs: object) -> None:
            raise startup_error()

        monkeypatch.setattr(chess.engine.SimpleEngine, "popen_uci", fail)

        with pytest.raises(expected_error):
            evaluate_game(game, self.NODE_LIMIT)


class TestWinChance:
    def test_uses_lichess_model(self) -> None:
        score = PovScore(Cp(100), chess.WHITE)

        result = win_chance(score, PlayerColour.WHITE)

        assert result == pytest.approx(0.591)

    def test_flips_for_black(self) -> None:
        score = PovScore(Cp(100), chess.WHITE)

        result = win_chance(score, PlayerColour.BLACK)

        assert result == pytest.approx(0.409)

    def test_ignores_which_side_scored(self) -> None:
        score = PovScore(Cp(100), chess.BLACK)

        result = win_chance(score, PlayerColour.BLACK)

        assert result == pytest.approx(0.591)

    @pytest.mark.parametrize(
        ("moves_to_mate", "expected_result"), [(1, 0.999), (3, 0.999), (4, 0.998)]
    )
    def test_with_mate_for_player(
        self, moves_to_mate: int, expected_result: float
    ) -> None:
        score = PovScore(Mate(moves_to_mate), chess.WHITE)

        result = win_chance(score, PlayerColour.WHITE)

        assert result == pytest.approx(expected_result)

    @pytest.mark.parametrize(
        ("moves_to_mate", "expected_result"), [(9, 0.012), (10, 0.017), (15, 0.017)]
    )
    def test_with_mate_against_player(
        self, moves_to_mate: int, expected_result: float
    ) -> None:
        score = PovScore(Mate(-moves_to_mate), chess.WHITE)

        result = win_chance(score, PlayerColour.WHITE)

        assert result == pytest.approx(expected_result)

    @pytest.mark.parametrize(
        ("turn_player", "expected_result"), [(chess.WHITE, 0), (chess.BLACK, 1)]
    )
    def test_with_mate_on_the_board(
        self, turn_player: bool, expected_result: float
    ) -> None:
        score = PovScore(Mate(0), turn_player)

        result = win_chance(score, PlayerColour.WHITE)

        assert result == expected_result

    @pytest.mark.parametrize(
        "high_score",
        [pytest.param(1000, id="boundary"), pytest.param(10000, id="past-boundary")],
    )
    def test_score_at_or_above_cap_has_no_effect(self, high_score: int) -> None:
        score = PovScore(Cp(high_score), chess.WHITE)

        result = win_chance(score, PlayerColour.WHITE)

        assert result == pytest.approx(0.975)


class TestBuildFactSheet:
    def test_builds_a_sheet_from_the_position(self) -> None:
        board = chess.Board()
        board.push(chess.Move.from_uci("d2d4"))
        board.push(chess.Move.from_uci("d7d5"))
        board.push(chess.Move.from_uci("g1f3"))
        board.push(chess.Move.from_uci("g8f6"))

        move_played = chess.Move.from_uci("b1d2")
        engine_result_before = InfoDict(
            score=PovScore(Cp(30), chess.WHITE),
            pv=[chess.Move.from_uci("c2c4"), chess.Move.from_uci("e7e6")],
        )
        engine_result_after = InfoDict(
            score=PovScore(Cp(10), chess.BLACK),
            pv=[chess.Move.from_uci("c7c5")],
        )

        result = _build_fact_sheet(
            board, move_played, engine_result_before, engine_result_after, chess.WHITE
        )

        assert result == FactSheet(
            move_number=3,
            move_played="Nbd2",
            score_before=Cp(30),
            score_after=Cp(-10),
            best_line=("c4", "e6"),
            opponent_best_line=("c5",),
        )

    def test_checkmate_leaves_no_opponent_line(self) -> None:
        board = chess.Board()
        board.push(chess.Move.from_uci("e2e4"))
        board.push(chess.Move.from_uci("e7e5"))
        board.push(chess.Move.from_uci("d1h5"))
        board.push(chess.Move.from_uci("b8c6"))
        board.push(chess.Move.from_uci("f1c4"))
        board.push(chess.Move.from_uci("g8f6"))

        move_played = chess.Move.from_uci("h5f7")
        engine_result_before = InfoDict(
            score=PovScore(Cp(30), chess.WHITE),
            pv=[chess.Move.from_uci("h5f7")],
        )
        engine_result_after = InfoDict(
            score=PovScore(Cp(10), chess.BLACK),
        )

        result = _build_fact_sheet(
            board, move_played, engine_result_before, engine_result_after, chess.WHITE
        )

        assert result.opponent_best_line == ()
