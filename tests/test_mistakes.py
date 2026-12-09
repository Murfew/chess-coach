from itertools import starmap

import pytest
from fake_engine import MakeEval

from chess_coach.mistakes import MINIMUM_WIN_CHANCE_DROP, biggest_mistakes


class TestBiggestMistakes:
    def test_keeps_the_three_biggest_drops_in_order(self, make_eval: MakeEval) -> None:
        biggest_mistake = make_eval(0.8, 0.1)
        second_biggest_mistake = make_eval(0.5, 0)
        third_biggest_mistake = make_eval(0.9, 0.7)
        mistake_cut_by_limit = make_eval(0.5, 0.4)
        evals = [
            third_biggest_mistake,
            biggest_mistake,
            second_biggest_mistake,
            mistake_cut_by_limit,
        ]

        mistakes = biggest_mistakes(evals)

        assert mistakes == [
            biggest_mistake,
            second_biggest_mistake,
            third_biggest_mistake,
        ]

    def test_breaks_ties_by_game_order(self, make_eval: MakeEval) -> None:
        first_tied_mistake = make_eval(0.2, 0.1)
        second_tied_mistake = make_eval(0.2, 0.1)
        biggest_mistake = make_eval(0.8, 0.1)
        second_biggest_mistake = make_eval(0.5, 0)
        evals = [
            first_tied_mistake,
            biggest_mistake,
            second_biggest_mistake,
            second_tied_mistake,
        ]

        mistakes = biggest_mistakes(evals)

        assert mistakes == [
            biggest_mistake,
            second_biggest_mistake,
            first_tied_mistake,
        ]

    @pytest.mark.parametrize(
        ("move_win_chances", "expected_positions"),
        [
            pytest.param([], [], id="no-moves"),
            pytest.param(
                [(0.4, 0.3), (0.7, 0.5)],
                [1, 0],
                id="fewer-than-three",
            ),
            pytest.param([(0.3, 0.3)], [], id="best-moves-only"),
            pytest.param([(0.3, 0.6)], [], id="gains-win-chance"),
            pytest.param(
                [(0.3, 0.3 - MINIMUM_WIN_CHANCE_DROP / 2)], [], id="small-drops"
            ),
            pytest.param(
                [(0.3, 0.4), (0.5, 0.1), (0.2, 0.2 - MINIMUM_WIN_CHANCE_DROP / 2)],
                [1],
                id="one-mistake-among-others",
            ),
            # 0.1 is a start where subtracting the minimum leaves exactly the minimum
            # as the drop; most starts are off by a float rounding error.
            pytest.param([(0.1, 0.1 - MINIMUM_WIN_CHANCE_DROP)], [0], id="at-minimum"),
        ],
    )
    def test_returns_only_mistakes(
        self,
        move_win_chances: list[tuple[float, float]],
        expected_positions: list[int],
        make_eval: MakeEval,
    ) -> None:
        evals = list(starmap(make_eval, move_win_chances))

        mistakes = biggest_mistakes(evals)

        assert mistakes == [evals[i] for i in expected_positions]
