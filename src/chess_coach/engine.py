from chess.engine import PovScore

from chess_coach.games import PlayerColour


def win_chance(score: PovScore, colour: PlayerColour) -> float:
    """Return the player's chance of winning from an engine score.

    Uses the Lichess win-chance model, which caps scores at ±1000 centipawns.
    A mate still to come gives the side giving it just under 1.0, less the
    further off it is: 0.999 for mate in 3 or fewer, falling to 0.983 from
    mate in 10. The side facing it gets the rest. A mate already on the
    board gives exactly 1.0 or 0.0.

    Args:
        score: Engine score, from either side's point of view.
        colour: The side the player had in the game.

    Returns:
        The player's win chance, from 0.0 to 1.0.
    """
    is_white = colour == PlayerColour.WHITE
    wdl = score.wdl(model="lichess").pov(is_white)
    return wdl.winning_chance()
