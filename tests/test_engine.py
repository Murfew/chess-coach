import chess
import pytest
from chess.engine import Cp, Mate, PovScore

from chess_coach.engine import win_chance
from chess_coach.games import PlayerColour


def test_uses_lichess_model() -> None:
    score = PovScore(Cp(100), chess.WHITE)

    result = win_chance(score, PlayerColour.WHITE)

    assert result == pytest.approx(0.591)


def test_flips_for_black() -> None:
    score = PovScore(Cp(100), chess.WHITE)

    result = win_chance(score, PlayerColour.BLACK)

    assert result == pytest.approx(0.409)


def test_ignores_which_side_scored() -> None:
    score = PovScore(Cp(100), chess.BLACK)

    result = win_chance(score, PlayerColour.BLACK)

    assert result == pytest.approx(0.591)


@pytest.mark.parametrize(
    ("moves_to_mate", "expected_result"), [(1, 0.999), (3, 0.999), (4, 0.998)]
)
def test_with_mate_for_player(moves_to_mate: int, expected_result: float) -> None:
    score = PovScore(Mate(moves_to_mate), chess.WHITE)

    result = win_chance(score, PlayerColour.WHITE)

    assert result == pytest.approx(expected_result)


@pytest.mark.parametrize(
    ("moves_to_mate", "expected_result"), [(9, 0.012), (10, 0.017), (15, 0.017)]
)
def test_with_mate_against_player(moves_to_mate: int, expected_result: float) -> None:
    score = PovScore(Mate(-moves_to_mate), chess.WHITE)

    result = win_chance(score, PlayerColour.WHITE)

    assert result == pytest.approx(expected_result)


@pytest.mark.parametrize(
    ("turn_player", "expected_result"), [(chess.WHITE, 0), (chess.BLACK, 1)]
)
def test_with_mate_on_the_board(turn_player: bool, expected_result: float) -> None:
    score = PovScore(Mate(0), turn_player)

    result = win_chance(score, PlayerColour.WHITE)

    assert result == expected_result


@pytest.mark.parametrize(
    "high_score",
    [pytest.param(1000, id="boundary"), pytest.param(10000, id="past-boundary")],
)
def test_score_at_or_above_cap_has_no_effect(high_score: int) -> None:
    score = PovScore(Cp(high_score), chess.WHITE)

    result = win_chance(score, PlayerColour.WHITE)

    assert result == pytest.approx(0.975)
