from pathlib import Path
from typing import Annotated

from pydantic import Field, PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from chess_coach.games import DB_PATH


class Settings(BaseSettings):
    """Configuration read from the environment and `.env`.

    Environment variables take precedence over `.env`, so a shell export
    overrides the file without editing it.
    """

    anthropic_api_key: Annotated[
        SecretStr, Field(min_length=1, validation_alias="ANTHROPIC_API_KEY")
    ]
    claude_model: str = Field(
        "claude-haiku-5-5", min_length=1, validation_alias="CLAUDE_MODEL"
    )
    db_path: Path = DB_PATH
    sync_months: PositiveInt = 3
    node_limit: PositiveInt = 200_000

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        str_strip_whitespace=True,
        env_prefix="CHESS_COACH_",
    )
