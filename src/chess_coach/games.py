import io
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from sqlite3 import Cursor, DatabaseError

import chess.pgn
from chess.pgn import Headers
from chesscom_fetch.client import (
    ChessClient,
    ChessClientError,
    PlayerNotFoundError,
)
from chesscom_fetch.database import DEFAULT_DB_PATH, get_connection, init_db
from chesscom_fetch.domain import Colour, Result
from chesscom_fetch.sync import sync
from httpx2 import Client

DB_PATH = DEFAULT_DB_PATH  # settings.py imports this, so only this module knows about chesscom-fetch.

# Coach names for chesscom-fetch's enums, so other modules never import chesscom-fetch.
GameResult = Result
PlayerColour = Colour


class ChessCoachError(Exception):
    """Base for errors the CLI shows as a one-line message."""


class InvalidUsernameError(ChessCoachError):
    """Raised when a username can't be a Chess.com username."""

    def __init__(self, username: str) -> None:
        self.username = username
        super().__init__(
            f"'{username}' isn't a valid Chess.com username; use only letters, digits, '_' and '-'."
        )


class UnknownPlayerError(ChessCoachError):
    """Raised when Chess.com has no player with the username."""

    def __init__(self, username: str) -> None:
        self.username = username
        super().__init__(
            f"Chess.com has no player named '{username}'; check the spelling."
        )


class ChesscomUnavailableError(ChessCoachError):
    """Raised when Chess.com fails: unreachable, too slow, rate-limited or bad data."""

    def __init__(self) -> None:
        super().__init__(
            "couldn't get games from Chess.com; check your connection and try again in a few minutes."
        )


class GameDatabaseError(ChessCoachError):
    """Raised when the game database can't be used or holds an unreadable game."""

    def __init__(self, path: Path) -> None:
        self.path = path
        super().__init__(
            f"can't use the game database at {path}; check CHESS_COACH_DB_PATH points to a writable location, or delete the file to start fresh."
        )


class NoRapidGamesError(ChessCoachError):
    """Raised when the player has no rapid games in the synced months."""

    def __init__(self, username: str, months: int) -> None:
        self.username = username
        self.months = months
        super().__init__(
            f"'{username}' has no rapid games in the synced months; play one, or raise CHESS_COACH_SYNC_MONTHS (now {months}) to look further back."
        )


@dataclass(frozen=True, slots=True)
class Game:
    """A player's game, seen from their side of the board.

    Attributes:
        end_date: The UTC day the game ended.
        opponent: The other player's Chess.com username, as Chess.com spells it.
        colour: The colour the player had.
        result: The game's result for the player.
        pgn: The full game in PGN.
    """

    end_date: date
    opponent: str
    colour: PlayerColour
    result: GameResult
    pgn: str


def _to_game(_cursor: Cursor, row: tuple[str, str, str, str, str]) -> Game:
    """Build a Game from a games-table row; used as the cursor's row_factory."""
    username, end_date, colour, result, pgn = row

    headers = _headers_from_pgn(pgn)
    opponent = (
        headers["Black"]
        if headers["White"].lower() == username.lower()
        else headers["White"]
    )

    return Game(
        end_date=date.fromisoformat(end_date),
        opponent=opponent,
        colour=PlayerColour(colour),
        result=GameResult(result),
        pgn=pgn,
    )


def _headers_from_pgn(pgn: str) -> Headers:
    """Return the PGN's headers, or raise ValueError if it has none."""
    headers = chess.pgn.read_headers(io.StringIO(pgn))
    if headers is None:
        raise ValueError("Game pgn has no headers.")
    return headers


def _normalize_username(username: str) -> str:
    """Return the username stripped and lowercased, or raise InvalidUsernameError."""
    normalized = username.strip().lower()
    if not re.fullmatch(r"[a-z0-9_-]+", normalized):
        raise InvalidUsernameError(username)
    return normalized


def _initialize_database(db_path: Path) -> None:
    """Create the database's folder and tables if they don't exist yet."""
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        init_db(db_path)
    except (OSError, DatabaseError) as err:
        raise GameDatabaseError(db_path) from err


def _end_time_from_pgn(pgn: str) -> datetime:
    """Return when the game ended, from its PGN EndDate and EndTime headers."""
    headers = _headers_from_pgn(pgn)

    return datetime.strptime(
        f"{headers['EndDate']} {headers['EndTime']}",
        "%Y.%m.%d %H:%M:%S",
    ).replace(tzinfo=UTC)


def _get_latest_rapid_game(db_path: Path, username: str) -> Game | None:
    """Return the player's latest rapid game, or None if they have none."""
    with get_connection(db_path) as conn:
        cur = conn.cursor()
        cur.execute(
            """--sql
            SELECT username, end_date, colour, result, pgn
            FROM games
            WHERE username = :username
            AND time_class = 'rapid'
            AND end_date = (
                SELECT MAX(end_date)
                FROM games
                WHERE username = :username
                AND time_class = 'rapid'
            )
            """,
            {"username": username},
        )
        cur.row_factory = _to_game
        games: list[Game] = cur.fetchall()

    if not games:
        return None

    return max(games, key=lambda game: _end_time_from_pgn(game.pgn))


def load_latest_rapid_game(
    http_client: Client, db_path: Path, username: str, months: int, today: date
) -> Game:
    """Sync the player's recent Chess.com games and load their latest rapid game.

    Args:
        http_client: The HTTP client for Chess.com requests; the caller closes it.
        db_path: The SQLite database to sync into and read from.
        username: The Chess.com username as the user typed it.
        months: How many recent months of archives to sync.
        today: The current UTC date; sets which months count as recent.

    Returns:
        The player's latest rapid game.

    Raises:
        InvalidUsernameError: The username has characters Chess.com doesn't allow.
        GameDatabaseError: The database couldn't be used or holds an unreadable game.
        UnknownPlayerError: Chess.com has no player with this username.
        ChesscomUnavailableError: Chess.com couldn't be reached or answered badly.
        NoRapidGamesError: The player has no rapid games in the synced months.
    """  # ruff: ignore[docstring-extraneous-exception]
    username = _normalize_username(username)
    chess_client = ChessClient(http_client, username)
    _initialize_database(db_path)

    try:
        sync(
            chess_client=chess_client,
            db_path=db_path,
            username=username,
            months=months,
            today=today,
        )
    except PlayerNotFoundError as err:
        raise UnknownPlayerError(username) from err
    except ChessClientError as err:
        raise ChesscomUnavailableError() from err
    except DatabaseError as err:
        raise GameDatabaseError(db_path) from err

    try:
        game = _get_latest_rapid_game(db_path, username)
    except (DatabaseError, ValueError, KeyError) as err:
        raise GameDatabaseError(db_path) from err

    if game is None:
        raise NoRapidGamesError(username, months)
    return game
