# chess-coach

A chess coach for your Chess.com games. It finds your biggest mistakes with
Stockfish and has Claude explain them from facts the engine checked, so the
explanations don't invent chess.

> Work in progress. Games come from the SQLite database built by
> [chesscom-fetch](https://github.com/Murfew/chesscom-fetch).

## Requirements

- Python 3.14+
- [uv](https://docs.astral.sh/uv/)
- [Stockfish](https://stockfishchess.org/download/) on your `PATH` (e.g. `sudo dnf install stockfish` or `brew install stockfish`)

## Installation

```bash
git clone https://github.com/Murfew/chess-coach.git
cd chess-coach
uv sync
cp .env.example .env   # then add your ANTHROPIC_API_KEY
```

## Usage

Show your win chance before and after each of your moves in your latest rapid
game. It syncs from Chess.com first, and the Stockfish analysis can take a minute:

```bash
uv run chess-coach explain your-username
# Latest rapid game: 2026-12-02 · vs bob · White · Loss
#  Move     Before  After  Change
#  1. e4       53%    53%       0
#  4. Nxe5     62%    54%      -8
#  5. Nxf7     46%     8%     -38
#  …
```

Ask Claude a question; the answer goes to stdout, so `> answer.md` saves it:

```bash
uv run chess-coach ask "Why is the Italian Game considered solid for beginners?"
```

Errors print one line to stderr and exit with status 1. Run
`uv run chess-coach --help` to list commands.

Settings come from `.env` or your environment:

| Variable                  | Default                   | Purpose                   |
| ------------------------- | ------------------------- | ------------------------- |
| `ANTHROPIC_API_KEY`       | required                  | Every command needs it    |
| `CLAUDE_MODEL`            | `claude-haiku-5-5`        | Model `ask` uses          |
| `CHESS_COACH_SYNC_MONTHS` | `3`                       | Months of games to sync   |
| `CHESS_COACH_DB_PATH`     | chesscom-fetch's database | Where games are stored    |
| `CHESS_COACH_NODE_LIMIT`  | `200000`                  | Engine nodes per position |

## Development

```bash
uv run pytest                 # tests
uv run ruff check             # lint
uv run ruff format --check    # formatting
uv run mypy src tests         # types
uv run pre-commit install     # once: gitleaks runs before each commit
```

Every change goes through an issue, a branch and a squash-merged pull request.

## License

[MIT](LICENSE)
