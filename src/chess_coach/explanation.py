from typing import Annotated, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    StringConstraints,
    model_validator,
)

SAN_PATTERN = r"^(?:O-O(?:-O)?|[KQRBN][a-h]?[1-8]?x?[a-h][1-8]|[a-h](?:x[a-h])?(?:[2-7]|[18]=[QRBN]))[+#]?$"
SanMove = Annotated[str, Field(pattern=SAN_PATTERN)]


class MistakeExplanation(BaseModel):
    """Claude's explanation of one mistake in the player's game."""

    model_config = ConfigDict(frozen=True)

    move_number: PositiveInt = Field(description="The move number of the mistake.")
    move_played: SanMove = Field(
        description="The move the player made, in SAN, without annotations like ! or ?."
    )
    better_move: SanMove = Field(
        description="The move the player should have made instead, in SAN, without annotations like ! or ?."
    )
    why: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)] = Field(
        description="A short, plain-words explanation of why the better move is better."
    )

    @model_validator(mode="after")
    def check_moves_differ(self) -> Self:
        """Reject an answer that recommends the move the player already made."""
        if self.move_played == self.better_move:
            raise ValueError("better_move must differ from move_played")
        return self
