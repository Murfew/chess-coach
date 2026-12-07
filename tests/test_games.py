import os
import re
from datetime import time, timedelta
from pathlib import Path

import chess
import pytest
from fake_chesscom import MONTHS, TODAY, USERNAME, FakeChesscom, StorePgn, api_game, utc
from httpx2 import ReadTimeout, TransportError, codes

from chess_coach.games import (
    ChesscomUnavailableError,
    GameDatabaseError,
    GameResult,
    InvalidUsernameError,
    NoRapidGamesError,
    PlayerColour,
    UnknownPlayerError,
    UnreadableGameError,
    load_latest_rapid_game,
)

PGN = api_game(utc(TODAY))["pgn"]


def test_returns_the_latest_rapid_game(chesscom: FakeChesscom, db_path: Path) -> None:
    yesterday = utc(TODAY - timedelta(days=1))
    before_yesterday = yesterday - timedelta(days=1)

    latest_rapid_game = api_game(yesterday)

    chesscom.add_games(
        api_game(before_yesterday),
        latest_rapid_game,
        api_game(utc(TODAY), time_class="blitz"),
    )

    game = load_latest_rapid_game(chesscom.client, db_path, USERNAME, MONTHS, TODAY)

    assert game.ended_at == yesterday
    assert game.opponent == latest_rapid_game["black"]["username"]
    assert game.colour == PlayerColour.WHITE
    assert game.result == GameResult.WIN
    assert list(game.parsed_pgn.mainline_moves()) == [chess.Move.from_uci("e2e4")]


def test_breaks_a_same_day_tie_by_end_time(
    chesscom: FakeChesscom, db_path: Path
) -> None:
    later_time = utc(TODAY, time(14, 30))
    earlier_time = utc(TODAY)
    chesscom.add_games(
        api_game(earlier_time), api_game(later_time, colour=PlayerColour.BLACK)
    )

    game = load_latest_rapid_game(chesscom.client, db_path, USERNAME, MONTHS, TODAY)

    assert game.colour == PlayerColour.BLACK


@pytest.mark.parametrize(
    "invalid_username",
    [
        pytest.param("", id="empty"),
        pytest.param("al ice", id="contains-space"),
        pytest.param("../x", id="contains-invalid-characters"),
    ],
)
def test_rejects_an_invalid_username(
    invalid_username: str, chesscom: FakeChesscom, db_path: Path
) -> None:
    with pytest.raises(InvalidUsernameError) as excinfo:
        load_latest_rapid_game(
            chesscom.client, db_path, invalid_username, MONTHS, TODAY
        )

    assert excinfo.value.username == invalid_username
    assert chesscom.requests == []


def test_unknown_player_raises(chesscom: FakeChesscom, db_path: Path) -> None:
    chesscom.fail_with(codes.NOT_FOUND)

    with pytest.raises(UnknownPlayerError) as excinfo:
        load_latest_rapid_game(chesscom.client, db_path, USERNAME, MONTHS, TODAY)

    assert excinfo.value.username == USERNAME


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(codes.INTERNAL_SERVER_ERROR, id="500"),
        pytest.param(ReadTimeout, id="timeout"),
    ],
)
def test_chesscom_failure_raises_unavailable(
    failure: int | type[TransportError], chesscom: FakeChesscom, db_path: Path
) -> None:
    chesscom.fail_with(failure)

    with pytest.raises(ChesscomUnavailableError):
        load_latest_rapid_game(chesscom.client, db_path, USERNAME, MONTHS, TODAY)


def test_no_rapid_games_raises(chesscom: FakeChesscom, db_path: Path) -> None:
    chesscom.add_games(
        api_game(
            utc(TODAY),
            time_class="blitz",
        )
    )

    with pytest.raises(NoRapidGamesError) as excinfo:
        load_latest_rapid_game(chesscom.client, db_path, USERNAME, MONTHS, TODAY)

    assert excinfo.value.months == MONTHS


@pytest.mark.parametrize(
    ("pgn", "expected_problem"),
    [
        pytest.param(
            "",
            "its PGN has no game in it",
            id="no-game",
        ),
        pytest.param(
            PGN.replace("1. e4", "1. e5"),
            "its PGN has illegal or unreadable moves",
            id="illegal-move",
        ),
        pytest.param(
            PGN.replace('[EndTime "00:00:00"]\n', ""),
            "its PGN has no EndTime header",
            id="missing-end-time",
        ),
        pytest.param(
            PGN.replace('[EndTime "00:00:00"]\n', '[EndTime "25:00:00"]\n'),
            "its PGN's EndDate or EndTime header is malformed",
            id="malformed-end-time",
        ),
    ],
)
def test_unreadable_pgn_raises(
    pgn: str,
    expected_problem: str,
    chesscom: FakeChesscom,
    db_path: Path,
    store_pgn: StorePgn,
) -> None:
    store_pgn(pgn)

    with pytest.raises(
        UnreadableGameError, match=re.escape(expected_problem)
    ) as excinfo:
        load_latest_rapid_game(chesscom.client, db_path, USERNAME, MONTHS, TODAY)

    assert excinfo.value.date == TODAY.isoformat()


def test_unusable_database_raises(chesscom: FakeChesscom, db_path: Path) -> None:
    db_path.parent.mkdir()
    db_path.write_bytes(os.urandom(1024))

    with pytest.raises(GameDatabaseError) as excinfo:
        load_latest_rapid_game(chesscom.client, db_path, USERNAME, MONTHS, TODAY)

    assert excinfo.value.path == db_path


def test_opponent_is_white_when_player_is_black(
    chesscom: FakeChesscom, db_path: Path
) -> None:
    game = api_game(utc(TODAY), colour=PlayerColour.BLACK)
    chesscom.add_games(game)

    latest_game = load_latest_rapid_game(
        chesscom.client, db_path, USERNAME, MONTHS, TODAY
    )

    assert latest_game.ended_at == utc(TODAY)
    assert latest_game.opponent == game["white"]["username"]
    assert latest_game.colour == PlayerColour.BLACK
    assert latest_game.result == GameResult.WIN
    assert list(latest_game.parsed_pgn.mainline_moves()) == [
        chess.Move.from_uci("e2e4")
    ]


def test_finds_opponent_when_header_case_differs(
    chesscom: FakeChesscom, db_path: Path
) -> None:
    game = api_game(
        utc(TODAY),
        username=USERNAME.capitalize(),
    )
    chesscom.add_games(game)

    latest_game = load_latest_rapid_game(
        chesscom.client, db_path, USERNAME, MONTHS, TODAY
    )

    assert latest_game.opponent == game["black"]["username"]
