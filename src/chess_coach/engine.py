from chess.engine import PovScore

from chess_coach.games import PlayerColour


def win_chance(score: PovScore, colour: PlayerColour) -> float:
    """Return the player's chance of winning from an engine score.

    Uses the Lichess win-chance model. A mate still to come gives 0.999 to
    the player giving it and 0.001 to the player facing it; a mate already
    on the board gives 1.0 and 0.0.

    Args:
        score: Engine score, from either side's point of view.
        colour: The side the player had in the game.

    Returns:
        The player's win chance, from 0.0 to 1.0.
    """
    is_white = colour == PlayerColour.WHITE
    wdl = score.wdl(model="lichess").pov(is_white)
    return wdl.winning_chance()
