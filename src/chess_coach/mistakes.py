import heapq

from chess_coach.engine import MoveEvaluation

MINIMUM_WIN_CHANCE_DROP = 0.05
MAX_MISTAKES = 3


def _win_chance_drop(move_eval: MoveEvaluation) -> float:
    """Return how much of the player's win chance a move gave away."""
    return move_eval.win_chance_before - move_eval.win_chance_after


def biggest_mistakes(evals: list[MoveEvaluation]) -> list[MoveEvaluation]:
    """Return up to MAX_MISTAKES of the player's moves that lost the most win chance.

    Moves that lost less than MINIMUM_WIN_CHANCE_DROP aren't mistakes, so a
    game can give fewer than MAX_MISTAKES, or none. Tied moves keep their game order.

    Args:
        evals: The player's moves, in game order.

    Returns:
        Up to MAX_MISTAKES moves, the biggest drop in win chance first.
    """
    return heapq.nlargest(
        MAX_MISTAKES,
        [
            move_eval
            for move_eval in evals
            if _win_chance_drop(move_eval) >= MINIMUM_WIN_CHANCE_DROP
        ],
        key=_win_chance_drop,
    )
