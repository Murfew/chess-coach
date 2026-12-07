from collections.abc import Callable
from datetime import UTC, date, datetime, time
from typing import TypedDict

from httpx2 import Client, MockTransport, Request, Response, TransportError

from chess_coach.games import Game, PlayerColour

USERNAME = "alice"
TODAY = date(2026, 12, 2)
MONTHS = 3
API_BASE = "https://api.chess.com/pub/player"

type LoadGameWith = Callable[[Game | Exception], None]
type StorePgn = Callable[[str], None]


class ApiPlayer(TypedDict):
    """One side of a game in the Chess.com API's JSON."""

    username: str
    rating: int
    result: str


class ApiGame(TypedDict):
    """One game in the Chess.com API's JSON."""

    url: str
    pgn: str
    end_time: int
    rated: bool
    time_class: str
    rules: str
    white: ApiPlayer
    black: ApiPlayer


def utc(day: date, time_of_day: time = time()) -> datetime:
    """Return day at time_of_day, midnight by default, as a UTC datetime."""
    return datetime.combine(day, time_of_day, UTC)


def api_game(
    end: datetime,
    time_class: str = "rapid",
    colour: PlayerColour = PlayerColour.WHITE,
    username: str = USERNAME,
) -> ApiGame:
    """Build one game as the Chess.com API sends it, won by the player.

    Args:
        end: When the game ended, in UTC.
        time_class: The API's time class, such as "rapid" or "blitz".
        colour: The colour the player had.
        username: The player's name as Chess.com spells it, in both the JSON
            and the PGN; defaults to USERNAME.

    Returns:
        The game's JSON as a dict; its `end_time` and PGN headers agree.
    """
    white, black = (
        (username, "opponent")
        if colour is PlayerColour.WHITE
        else ("opponent", username)
    )
    pgn = (
        f'[White "{white}"]\n'
        f'[Black "{black}"]\n'
        f'[EndDate "{end:%Y.%m.%d}"]\n'
        f'[EndTime "{end:%H:%M:%S}"]\n'
        "\n"
        "1. e4 *\n"
    )
    # The database skips a URL it already holds, so each end time gets its own.
    url = f"https://www.chess.com/game/live/{int(end.timestamp())}"
    return {
        "url": url,
        "pgn": pgn,
        "end_time": int(end.timestamp()),
        "rated": True,
        "time_class": time_class,
        "rules": "chess",
        "white": {
            "username": white,
            "rating": 1500,
            "result": "win" if white == username else "resigned",
        },
        "black": {
            "username": black,
            "rating": 1500,
            "result": "win" if black == username else "resigned",
        },
    }


class FakeChesscom:
    """A fake Chess.com archive API, reachable only through `client`.

    Attributes:
        client: The HTTP client to pass to the code under test.
        requests: Every request the client sent, in order.
    """

    def __init__(self) -> None:
        self._games: list[ApiGame] = []
        self._failure: int | type[TransportError] | None = None
        self.requests: list[Request] = []
        self.client = Client(transport=MockTransport(self._handle))

    def add_games(self, *games: ApiGame) -> None:
        """Serve these games, each in the archive month it ended in."""
        self._games.extend(games)

    def fail_with(self, failure: int | type[TransportError]) -> None:
        """Answer every request with this status code, or raise this transport error."""
        self._failure = failure

    def _month_of(self, game: ApiGame) -> str:
        """Return the game's archive month as "YYYY/MM"."""
        return f"{datetime.fromtimestamp(game['end_time'], UTC):%Y/%m}"

    def _handle(self, request: Request) -> Response:
        """Answer one request the way Chess.com would."""
        self.requests.append(request)
        if isinstance(self._failure, int):
            # Retry-After 0 stops ChessClient sleeping for real before it retries a 429.
            return Response(self._failure, headers={"retry-after": "0"})
        if self._failure is not None:
            raise self._failure("fake failure", request=request)

        player_games = request.url.path.removeprefix("/pub/player/")
        username, _, rest = player_games.partition("/games/")
        if rest == "archives":
            months = sorted({self._month_of(game) for game in self._games})
            urls = [f"{API_BASE}/{username}/games/{month}" for month in months]
            return Response(200, json={"archives": urls})
        games = [game for game in self._games if self._month_of(game) == rest]
        return Response(200, json={"games": games})
