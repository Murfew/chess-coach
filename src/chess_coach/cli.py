from datetime import UTC, date, datetime
from typing import Annotated, assert_never

import typer
from chess.engine import Score
from httpx2 import Client
from pydantic import ValidationError
from rich.console import Console
from rich.markup import escape
from rich.padding import Padding
from rich.rule import Rule
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

from chess_coach.claude import ClaudeError, build_client, get_answer
from chess_coach.engine import MoveEvaluation, evaluate_game
from chess_coach.errors import ChessCoachError
from chess_coach.games import GameResult, PlayerColour, load_latest_rapid_game
from chess_coach.mistakes import MINIMUM_WIN_CHANCE_DROP, biggest_mistakes
from chess_coach.settings import Settings

app = typer.Typer()
console = Console(
    soft_wrap=True,
    highlight=False,
    theme=Theme({"label": "dim", "move": "bold", "good": "green", "bad": "red"}),
)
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


def _format_score(score: Score) -> str:
    """Return a score in pawns, like +0.6, or as a mate, like M3 or -M3."""
    moves_to_mate = score.mate()
    if moves_to_mate is not None:
        return f"{'-' if moves_to_mate < 0 else ''}M{abs(moves_to_mate)}"

    # Mates returned above, so mate_score is never used; it only types score() as int.
    return f"{score.score(mate_score=100_000) / 100:+.1f}"


def _format_line(
    moves: tuple[str, ...],
    move_number: int,
    first_move_white: bool,
    first_move_style: str,
) -> Text:
    """Return a line of SAN moves with move numbers, its first move styled."""
    line = Text()

    if first_move_white:
        line.append(f"{move_number}. ")
    else:
        line.append(f"{move_number}... ")

    for i, move in enumerate(moves):
        if i == 0:
            line.append(f"{move}", style=first_move_style)
            continue

        if i % 2 == int(not first_move_white):
            line.append(f" {move_number + (i + 1) // 2}.")

        line.append(f" {move}")

    return line


def _print_mistake(
    rank: int, mistake: MoveEvaluation, player_colour: PlayerColour
) -> None:
    """Print one mistake's header line, then its fact sheet indented beneath it."""
    is_white = player_colour == PlayerColour.WHITE
    dots = "." if is_white else "..."

    console.print(
        Text.assemble(
            f"{rank:>2}",
            "  ",
            (
                f"{mistake.move_number}{dots} {mistake.san}?",
                "move",
            ),
            "   ",
            (
                f"{mistake.win_chance_after - mistake.win_chance_before:.0%} win chance",
                "bad",
            ),
        )
    )

    grid = Table.grid(padding=(0, 2))

    grid.add_column(width=9, style="label")
    grid.add_column()

    grid.add_row(
        "Score",
        Text.assemble(
            _format_score(mistake.fact_sheet.score_before),
            " → ",
            (_format_score(mistake.fact_sheet.score_after), "bad"),
        ),
    )
    grid.add_row(
        "Better",
        Text.assemble(
            f"{mistake.move_number}{dots} ",
            (mistake.fact_sheet.best_line[0], "good"),
        ),
    )
    grid.add_row(
        "Best line",
        _format_line(
            mistake.fact_sheet.best_line,
            mistake.move_number,
            is_white,
            "good",
        ),
    )
    grid.add_row(
        "Punished",
        _format_line(
            mistake.fact_sheet.opponent_best_line,
            mistake.move_number if is_white else mistake.move_number + 1,
            not is_white,
            "bad",
        ),
    )

    console.print(Padding(grid, (0, 0, 0, 4)))


@app.callback()
def main() -> None:
    """Find and explain the mistakes in your Chess.com games."""


@app.command()
def explain(
    username: Annotated[str, typer.Argument(help="Your Chess.com username.")],
) -> None:
    """Show the biggest mistakes in your latest rapid game, with the engine's facts."""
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

    mistakes = biggest_mistakes(evals)
    console.print()

    if mistakes:
        if len(mistakes) == 1:
            title = "Your biggest mistake"
        else:
            title = f"Your {len(mistakes)} biggest mistakes"

        console.print(Rule(title, align="left", style="label"))

        for rank, mistake in enumerate(mistakes, 1):
            console.print()
            _print_mistake(rank, mistake, game.colour)

    else:
        console.print(
            f"No mistakes: no move cost you {MINIMUM_WIN_CHANCE_DROP:.0%} or more win chance.",
            style="good",
        )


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
