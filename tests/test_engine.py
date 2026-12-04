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
    ("player_colour", "chess_colour"),
    [(PlayerColour.WHITE, chess.WHITE), (PlayerColour.BLACK, chess.BLACK)],
)
def test_with_mate_for_player(player_colour: PlayerColour, chess_colour: bool) -> None:
    score = PovScore(Mate(3), chess_colour)

    result = win_chance(score, player_colour)

    assert result == pytest.approx(0.999)


@pytest.mark.parametrize(
    ("player_colour", "chess_colour"),
    [(PlayerColour.WHITE, chess.WHITE), (PlayerColour.BLACK, chess.BLACK)],
)
def test_with_mate_against_player(
    player_colour: PlayerColour, chess_colour: bool
) -> None:
    score = PovScore(Mate(-2), chess_colour)

    result = win_chance(score, player_colour)

    assert result == pytest.approx(0.001)
