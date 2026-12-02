import os
from datetime import UTC, datetime, time, timedelta
from pathlib import Path

import pytest
from chesscom_fetch.domain import Colour, Result
from fake_chesscom import TODAY, USERNAME, FakeChesscom, api_game
from httpx2 import ReadTimeout, TransportError, codes

from chess_coach.games import (
    ChesscomUnavailableError,
    Game,
    GameDatabaseError,
    InvalidUsernameError,
    NoRapidGamesError,
    UnknownPlayerError,
    load_latest_rapid_game,
)


def test_returns_the_latest_rapid_game(chesscom: FakeChesscom, db_path: Path) -> None:
    yesterday = TODAY - timedelta(days=1)
    before_yesterday = yesterday - timedelta(days=1)

    latest_rapid_game = api_game(datetime.combine(yesterday, datetime.min.time(), UTC))

    chesscom.add_games(
        api_game(datetime.combine(before_yesterday, datetime.min.time(), UTC)),
        latest_rapid_game,
        api_game(datetime.combine(TODAY, datetime.min.time(), UTC), time_class="blitz"),
    )

    game = load_latest_rapid_game(chesscom.client, db_path, USERNAME, 3, TODAY)

    assert game == Game(
        end_date=yesterday,
        colour=Colour.WHITE,
        result=Result.WIN,
        pgn=latest_rapid_game["pgn"],
    )


def test_breaks_a_same_day_tie_by_end_time(
    chesscom: FakeChesscom, db_path: Path
) -> None:
    later_time = datetime.combine(TODAY, time(14, 30), UTC)
    earlier_time = datetime.combine(TODAY, datetime.min.time(), UTC)
    chesscom.add_games(
        api_game(later_time, colour=Colour.BLACK), api_game(earlier_time)
    )

    game = load_latest_rapid_game(chesscom.client, db_path, USERNAME, 3, TODAY)

    assert game.colour == Colour.BLACK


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
        load_latest_rapid_game(chesscom.client, db_path, invalid_username, 3, TODAY)

    assert excinfo.value.username == invalid_username
    assert chesscom.requests == []


def test_unknown_player_raises(chesscom: FakeChesscom, db_path: Path) -> None:
    chesscom.fail_with(codes.NOT_FOUND)

    with pytest.raises(UnknownPlayerError) as excinfo:
        load_latest_rapid_game(chesscom.client, db_path, USERNAME, 3, TODAY)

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
        load_latest_rapid_game(chesscom.client, db_path, USERNAME, 3, TODAY)


def test_no_rapid_games_raises(chesscom: FakeChesscom, db_path: Path) -> None:
    chesscom.add_games(
        api_game(datetime.combine(TODAY, datetime.min.time(), UTC), time_class="blitz")
    )

    with pytest.raises(NoRapidGamesError) as excinfo:
        load_latest_rapid_game(chesscom.client, db_path, USERNAME, 3, TODAY)

    assert excinfo.value.months == 3


def test_unusable_database_raises(chesscom: FakeChesscom, db_path: Path) -> None:
    db_path.parent.mkdir()
    db_path.write_bytes(os.urandom(1024))

    with pytest.raises(GameDatabaseError) as excinfo:
        load_latest_rapid_game(chesscom.client, db_path, USERNAME, 3, TODAY)

    assert excinfo.value.path == db_path
