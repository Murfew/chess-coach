import pytest
from fake_claude import EXPLANATION
from pydantic import ValidationError

from chess_coach.explanation import MistakeExplanation


class TestMistakeExplanation:
    @pytest.mark.parametrize("move", ["O-O", "O-O-O+", "Nbd7", "R1e2", "exd8=Q#", "e4"])
    def test_accepts_valid_moves(self, move: str) -> None:
        explanation = EXPLANATION | {"better_move": move}

        assert MistakeExplanation.model_validate(explanation).better_move == move

    @pytest.mark.parametrize(
        "data",
        [
            pytest.param(EXPLANATION | {"better_move": "Nf9"}, id="off-board"),
            pytest.param(EXPLANATION | {"move_played": "e8"}, id="pawn-no-promotion"),
            pytest.param(EXPLANATION | {"better_move": "Qxb7"}, id="same-move"),
            pytest.param(EXPLANATION | {"move_number": 0}, id="move-number-zero"),
            pytest.param(
                {k: v for k, v in EXPLANATION.items() if k != "why"}, id="missing-why"
            ),
        ],
    )
    def test_rejects_invalid_answer(self, data: dict[str, object]) -> None:
        with pytest.raises(ValidationError):
            MistakeExplanation.model_validate(data)
