class ChessCoachError(Exception):
    """Base for errors the CLI shows as a one-line message."""


class UnreadableGameError(ChessCoachError):
    """Base for errors about a part of a stored game's PGN that can't be read."""

    def __init__(self, date: str, part: str) -> None:
        self.date = date
        self.part = part

        super().__init__(
            f"can't read your game from {date}: its PGN has unreadable {part}; please report this as a bug."
        )
