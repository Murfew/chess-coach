import heapq
from dataclasses import dataclass

import chess.engine
from chess.engine import EngineError, PovScore

from chess_coach.errors import ChessCoachError
from chess_coach.games import Game, PlayerColour

MINIMUM_WIN_CHANCE_DROP = 0.05
MAX_MISTAKES = 3


class MissingStockfishError(ChessCoachError):
    """Raised when Stockfish can't be found on the PATH."""

    def __init__(self) -> None:
        super().__init__(
            "Stockfish isn't installed or isn't on your PATH; install it from https://stockfishchess.org/download/ and try again."
        )


class StockfishFailedError(ChessCoachError):
    """Raised when Stockfish can't be run or fails while analysing a game."""

    def __init__(self) -> None:
        super().__init__(
            "Stockfish failed while analysing your game; check that stockfish runs from your terminal, then try again."
        )


@dataclass(frozen=True, slots=True)
class MoveEvaluation:
    """One of the player's moves, with their win chance either side of it.

    Attributes:
        move_number: The move's number in the game, as written in the PGN.
        san: The move in SAN.
        win_chance_before: The player's win chance before the move, from 0.0 to 1.0.
        win_chance_after: The player's win chance after the move, from 0.0 to 1.0.
    """

    move_number: int
    san: str
    win_chance_before: float
    win_chance_after: float


def _player_colour_to_chess_colour(player_colour: PlayerColour) -> chess.Color:
    """Return python-chess's colour for the side the player had."""
    return chess.WHITE if player_colour == PlayerColour.WHITE else chess.BLACK


def _win_chance_drop(move_eval: MoveEvaluation) -> float:
    """Return how much of the player's win chance a move gave away."""
    return move_eval.win_chance_before - move_eval.win_chance_after


def win_chance(score: PovScore, colour: PlayerColour) -> float:
    """Return the player's chance of winning from an engine score.

    Uses the Lichess win-chance model, which caps scores at ±1000 centipawns.
    A mate still to come gives the side giving it just under 1.0, less the
    further off it is: 0.999 for mate in 3 or fewer, falling to 0.983 from
    mate in 10. The side facing it gets the rest. A mate already on the
    board gives exactly 1.0 or 0.0.

    Args:
        score: Engine score, from either side's point of view.
        colour: The side the player had in the game.

    Returns:
        The player's win chance, from 0.0 to 1.0.
    """
    wdl = score.wdl(model="lichess").pov(_player_colour_to_chess_colour(colour))
    return wdl.winning_chance()


def evaluate_game(game: Game, node_limit: int) -> list[MoveEvaluation]:
    """Return the player's win chance before and after each of their moves.

    Stockfish evaluates every position in the game once, so a game costs one
    engine call per move plus one for the starting position.

    Args:
        game: The game to evaluate, with the colour the player had.
        node_limit: How many nodes Stockfish may search in each position.

    Returns:
        One evaluation per move the player made, in the order they were played.

    Raises:
        MissingStockfishError: If Stockfish isn't on the PATH.
        StockfishFailedError: If Stockfish can't be run or fails mid-analysis.
    """
    board = chess.Board()
    limit = chess.engine.Limit(nodes=node_limit)
    player_chess_colour = _player_colour_to_chess_colour(game.colour)
    evals: list[MoveEvaluation] = []

    try:
        engine = chess.engine.SimpleEngine.popen_uci("stockfish")
    except FileNotFoundError as err:
        raise MissingStockfishError() from err
    except (EngineError, OSError) as err:
        raise StockfishFailedError() from err

    with engine:
        try:
            engine.configure({"Threads": 1})
            score_before = engine.analyse(board, limit)["score"]
        except EngineError as err:
            raise StockfishFailedError() from err

        for move in game.moves:
            move_number = board.fullmove_number
            san = board.san(move)
            is_player_move = board.turn == player_chess_colour

            board.push(move)

            try:
                score_after = engine.analyse(board, limit)["score"]
            except EngineError as err:
                raise StockfishFailedError() from err

            if is_player_move:
                evals.append(
                    MoveEvaluation(
                        move_number=move_number,
                        san=san,
                        win_chance_before=win_chance(score_before, game.colour),
                        win_chance_after=win_chance(score_after, game.colour),
                    )
                )

            score_before = score_after

    return evals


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
