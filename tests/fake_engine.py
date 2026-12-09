from collections.abc import Callable
from types import TracebackType
from typing import Self

import chess
from chess.engine import Cp, InfoDict, Limit, PovScore

from chess_coach.engine import MoveEvaluation

GAME_PGN = "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 *"
"""Six plies, so White and Black each have three moves."""

EVEN = PovScore(Cp(0), chess.WHITE)

type EvaluateWith = Callable[[list[MoveEvaluation] | Exception], None]

type MakeEval = Callable[[float, float], MoveEvaluation]


class FakeEngine:
    """Stands in for `SimpleEngine`; records what it's asked and answers from `scores`.

    Attributes:
        scores: Scores to return, one per `analyse` call, in order; when
            empty, every position scores `EVEN`.
        error: Raised by `analyse` when set, from call `error_from_call` on.
        error_from_call: The first `analyse` call, counting from 1, that raises `error`.
        options: Every option passed to `configure`.
        analysed: The FEN of each position analysed, in order.
        limits: The limit of each `analyse` call, in order.
        closed: Whether `quit` or `close` ran, as leaving a `with` block does.
    """

    def __init__(self) -> None:
        self.scores: list[PovScore] = []
        self.error: Exception | None = None
        self.error_from_call = 1
        self.options: dict[str, object] = {}
        self.analysed: list[str] = []
        self.limits: list[Limit] = []
        self.closed = False

    def configure(self, options: dict[str, object]) -> None:
        """Record the options."""
        self.options.update(options)

    def analyse(self, board: chess.Board, limit: Limit) -> InfoDict:
        """Record the position and return the next score."""
        # A raising call stops the game, so it is always one past the recorded ones.
        if self.error is not None and len(self.analysed) + 1 >= self.error_from_call:
            raise self.error
        self.analysed.append(board.fen())
        self.limits.append(limit)
        score = self.scores[len(self.analysed) - 1] if self.scores else EVEN
        return {"score": score}

    def quit(self) -> None:
        """Mark the engine closed."""
        self.closed = True

    def close(self) -> None:
        """Mark the engine closed."""
        self.closed = True

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
