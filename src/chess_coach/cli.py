from datetime import UTC, date, datetime
from typing import Annotated, assert_never

import typer
from httpx2 import Client
from pydantic import ValidationError
from rich.console import Console
from rich.markup import escape
from rich.table import Table

from chess_coach.claude import ClaudeError, build_client, get_answer
from chess_coach.engine import MoveEvaluation, evaluate_game
from chess_coach.errors import ChessCoachError
from chess_coach.games import GameResult, PlayerColour, load_latest_rapid_game
from chess_coach.settings import Settings

app = typer.Typer()
console = Console(soft_wrap=True, highlight=False)
err_console = Console(stderr=True, soft_wrap=True)


def _today_utc() -> date:
    """Return today's date in UTC; a separate function so tests can fix the date."""
    return datetime.now(tz=UTC).date()


def _print_error(message: str) -> None:
    """Print a message to stderr after a red "Error:" label."""
    err_console.print(f"[bold red]Error:[/bold red] {escape(message)}")


def _load_settings() -> Settings:
    """Load settings, or print each problem and exit if any are invalid."""
    try:
        settings = Settings()
    except ValidationError as err:
        for problem in err.errors():
            env_var = str(problem["loc"][0]).upper()

            if problem["type"] == "missing" or (
                env_var == "ANTHROPIC_API_KEY" and problem["type"] == "too_short"
            ):
                _print_error(
                    f"{env_var} is not set; add it to your environment or .env."
                )
            else:
                _print_error(
                    f"{env_var} is invalid ({problem['msg'].lower()}); check your environment or .env."
                )
        raise typer.Exit(1) from err
    else:
        return settings


def _print_move_eval_table(
    evals: list[MoveEvaluation], player_colour: PlayerColour
) -> None:
    """Print each of the player's moves with their win chance before and after it."""
    table = Table(box=None, show_edge=False, header_style="dim")
    table.add_column("Move", justify="left")
    table.add_column("Before", justify="right")
    table.add_column("After", justify="right")
    table.add_column("Change", justify="right")

    move_dots = "..." if player_colour == PlayerColour.BLACK else ". "

    for move_eval in evals:
        before = round(move_eval.win_chance_before * 100)
        after = round(move_eval.win_chance_after * 100)

        change = after - before
        change_colour = "green" if change > 0 else "red" if change < 0 else "dim"
        change_string = f"{change:+}" if change else "0"

        table.add_row(
            f"{move_eval.move_number}{move_dots}{move_eval.san}",
            f"{before}%",
            f"{after}%",
            f"[{change_colour}]{change_string}[/{change_colour}]",
        )

    console.print(table)


@app.callback()
def main() -> None:
    """Find and explain the mistakes in your Chess.com games."""


@app.command()
def explain(
    username: Annotated[str, typer.Argument(help="Your Chess.com username.")],
) -> None:
    """Show your win chance before and after each move in your latest rapid game."""
    settings = _load_settings()
    with Client() as http_client:
        try:
            game = load_latest_rapid_game(
                http_client,
                settings.db_path,
                username,
                settings.sync_months,
                _today_utc(),
            )
        except ChessCoachError as err:
            _print_error(str(err))
            raise typer.Exit(1) from err

    match game.result:
        case GameResult.WIN:
            result_colour = "green"
        case GameResult.DRAW:
            result_colour = "yellow"
        case GameResult.LOSS:
            result_colour = "red"
        case _:
            assert_never(game.result)

    console.print(
        f"[dim]Latest rapid game:[/dim] {game.ended_at.date()} · vs {escape(game.opponent)} · {game.colour.capitalize()} · [{result_colour}]{game.result.capitalize()}[/{result_colour}]"
    )

    try:
        with console.status("Analysing your moves with Stockfish...", spinner="dots"):
            evals = evaluate_game(game, settings.node_limit)
    except ChessCoachError as err:
        _print_error(str(err))
        raise typer.Exit(1) from err

    _print_move_eval_table(evals, game.colour)


@app.command()
def ask(
    question: Annotated[
        str, typer.Argument(help="The question to ask Claude, in quotes.")
    ],
) -> None:
    """Ask Claude a question and print its answer."""
    question = question.strip()
    if not question:
        _print_error(
            'the question is empty; pass it in quotes, e.g. chess-coach ask "…".'
        )
        raise typer.Exit(1)

    settings = _load_settings()
    client = build_client(settings.anthropic_api_key.get_secret_value())
    model = settings.claude_model

    try:
        answer, outcome = get_answer(client, model, question)
    except ClaudeError as err:
        _print_error(str(err))
        raise typer.Exit(1) from err

    match outcome:
        case "answered":
            console.print(answer, markup=False, emoji=False)
        case "cut off":
            err_console.print(
                "[yellow]Stopped:[/yellow] Claude's answer was cut off before it finished; try a narrower question."
            )
            raise typer.Exit(1)
        case "declined":
            err_console.print(
                "[yellow]Stopped:[/yellow] Claude declined to answer this question."
            )
            raise typer.Exit(1)
