from dataclasses import dataclass

import chess.engine
from chess import Board, Color, Move
from chess.engine import EngineError, InfoDict, PovScore, Score

from chess_coach.errors import ChessCoachError
from chess_coach.games import Game, PlayerColour

ENGINE_LINE_LENGTH_PLY = 6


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
class FactSheet:
    """Engine-checked facts about one of the player's moves, in SAN.

    The model may only claim what is on this sheet, so every fact here
    comes from Stockfish, never from the model.

    Attributes:
        move_number: The move's number in the game, as written in the PGN.
        move_played: The move the player made.
        score_before: The engine's score before the move, from the player's side.
        score_after: The engine's score after the move, from the player's side.
        best_line: The engine's best line from the position before the move,
            starting with the engine's best move.
        opponent_best_line: The opponent's best line after the move played,
            showing how it can be punished.
    """

    move_number: int
    move_played: str
    score_before: Score
    score_after: Score
    best_line: tuple[str, ...]
    opponent_best_line: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MoveEvaluation:
    """One of the player's moves, with their win chance either side of it and its facts.

    Attributes:
        move_number: The move's number in the game, as written in the PGN.
        san: The move in SAN.
        win_chance_before: The player's win chance before the move, from 0.0 to 1.0.
        win_chance_after: The player's win chance after the move, from 0.0 to 1.0.
        fact_sheet: The engine-checked facts about the move, for explaining it.
    """

    move_number: int
    san: str
    win_chance_before: float
    win_chance_after: float
    fact_sheet: FactSheet


def _player_colour_to_chess_colour(player_colour: PlayerColour) -> chess.Color:
    """Return python-chess's colour for the side the player had."""
    return chess.WHITE if player_colour == PlayerColour.WHITE else chess.BLACK


def _to_san(board: Board, moves: list[Move]) -> tuple[str, ...]:
    """Return the moves in SAN, each in the position it is played from."""
    board = board.copy()
    san_moves = []
    for move in moves:
        san_moves.append(board.san(move))
        board.push(move)
    return tuple(san_moves)


def _build_fact_sheet(
    board: Board,
    move: Move,
    engine_result_before: InfoDict,
    engine_result_after: InfoDict,
    chess_colour: Color,
) -> FactSheet:
    """Return the facts about a move on this board, scored from chess_colour's side."""
    board = board.copy()

    player_line = engine_result_before["pv"]
    move_played = board.san(move)
    move_number = board.fullmove_number
    best_line = _to_san(board, player_line[:ENGINE_LINE_LENGTH_PLY])

    board.push(move)

    opponent_line = engine_result_after.get("pv", [])
    opponent_best_line = _to_san(board, opponent_line[:ENGINE_LINE_LENGTH_PLY])

    return FactSheet(
        move_played=move_played,
        move_number=move_number,
        score_before=engine_result_before["score"].pov(chess_colour),
        score_after=engine_result_after["score"].pov(chess_colour),
        best_line=best_line,
        opponent_best_line=opponent_best_line,
    )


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
    """Return the player's win chance and fact sheet for each of their moves.

    Stockfish evaluates every position in the game once, so a game costs one
    engine call per move plus one for the starting position. The fact sheets
    reuse those same results, so they cost no extra engine calls.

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
            engine_result_before = engine.analyse(board, limit)
        except EngineError as err:
            raise StockfishFailedError() from err

        for move in game.moves:
            move_number = board.fullmove_number
            san = board.san(move)
            is_player_move = board.turn == player_chess_colour

            board_before_move = board.copy()

            board.push(move)

            try:
                engine_result_after = engine.analyse(board, limit)
            except EngineError as err:
                raise StockfishFailedError() from err

            if is_player_move:
                evals.append(
                    MoveEvaluation(
                        move_number=move_number,
                        san=san,
                        win_chance_before=win_chance(
                            engine_result_before["score"], game.colour
                        ),
                        win_chance_after=win_chance(
                            engine_result_after["score"], game.colour
                        ),
                        fact_sheet=_build_fact_sheet(
                            board_before_move,
                            move,
                            engine_result_before,
                            engine_result_after,
                            player_chess_colour,
                        ),
                    )
                )

            engine_result_before = engine_result_after

    return evals
