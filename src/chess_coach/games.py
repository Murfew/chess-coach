import io
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from sqlite3 import Cursor, DatabaseError

from chess import Move
from chess.pgn import read_game
from chesscom_fetch.client import (
    ChessClient,
    ChessClientError,
    PlayerNotFoundError,
)
from chesscom_fetch.database import DEFAULT_DB_PATH, get_connection, init_db
from chesscom_fetch.domain import Colour, Result
from chesscom_fetch.sync import sync
from httpx2 import Client

from chess_coach.errors import ChessCoachError

DB_PATH = DEFAULT_DB_PATH  # settings.py imports this, so only this module knows about chesscom-fetch.

# Coach names for chesscom-fetch's enums, so other modules never import chesscom-fetch.
GameResult = Result
PlayerColour = Colour

REQUIRED_PGN_HEADERS = ("White", "Black", "EndDate", "EndTime")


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
    """Raised when the game database can't be used."""

    def __init__(self, path: Path) -> None:
        self.path = path
        super().__init__(
            f"can't use the game database at {path}; check that CHESS_COACH_DB_PATH points to a readable, writable SQLite file."
        )


class UnreadableGameError(ChessCoachError):
    """Raised when a stored game's PGN can't be read or lacks a header we need."""

    def __init__(self, date: str, problem: str) -> None:
        self.date = date
        self.problem = problem

        super().__init__(
            f"can't read your game from {date}: {problem}; please report this as a bug."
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
        ended_at: The UTC datetime the game ended.
        opponent: The other player's Chess.com username, as Chess.com spells it.
        colour: The colour the player had.
        result: The game's result for the player.
        moves: The game's main-line moves in order.
    """

    ended_at: datetime
    opponent: str
    colour: PlayerColour
    result: GameResult
    moves: tuple[Move, ...]


def _to_game(_cursor: Cursor, row: tuple[str, str, str, str, str]) -> Game:
    """Build a Game from a games-table row; used as the cursor's row_factory."""
    username, end_date, colour, result, pgn = row

    parsed_pgn = read_game(io.StringIO(pgn))
    if parsed_pgn is None:
        raise UnreadableGameError(end_date, "its PGN has no game in it")
    if parsed_pgn.errors:
        raise UnreadableGameError(end_date, "its PGN has illegal or unreadable moves")

    headers = parsed_pgn.headers

    for header in REQUIRED_PGN_HEADERS:
        if headers.get(header) is None:
            raise UnreadableGameError(end_date, f"its PGN has no {header} header")

    opponent = (
        headers["Black"]
        if headers["White"].lower() == username.lower()
        else headers["White"]
    )

    try:
        ended_at = datetime.strptime(
            f"{headers['EndDate']} {headers['EndTime']}",
            "%Y.%m.%d %H:%M:%S",
        ).replace(tzinfo=UTC)
    except ValueError as err:
        raise UnreadableGameError(
            end_date, "its PGN's EndDate or EndTime header is malformed"
        ) from err

    return Game(
        ended_at=ended_at,
        opponent=opponent,
        colour=PlayerColour(colour),
        result=GameResult(result),
        moves=tuple(parsed_pgn.mainline_moves()),
    )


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


def _get_latest_rapid_game(db_path: Path, username: str) -> Game | None:
    """Return the player's latest rapid game, or None if they have none."""
    with get_connection(db_path) as conn:
        cur = conn.cursor()
        cur.row_factory = _to_game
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
        games: list[Game] = cur.fetchall()

    if not games:
        return None

    return max(games, key=lambda game: game.ended_at)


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
        GameDatabaseError: The database couldn't be used.
        UnknownPlayerError: Chess.com has no player with this username.
        ChesscomUnavailableError: Chess.com couldn't be reached or answered badly.
        NoRapidGamesError: The player has no rapid games in the synced months.
        UnreadableGameError: A stored game's PGN has no game in it, has illegal
            or unreadable moves, lacks a required header, or has a malformed
            EndDate or EndTime header.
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
    except DatabaseError as err:
        raise GameDatabaseError(db_path) from err

    if game is None:
        raise NoRapidGamesError(username, months)
    return game
