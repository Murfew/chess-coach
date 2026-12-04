from collections.abc import Callable
from typing import Annotated, Literal, NamedTuple, Self, assert_never

from anthropic import (
    Anthropic,
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    Timeout,
)
from anthropic.types import StopReason, TextBlock
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    StringConstraints,
    ValidationError,
    model_validator,
)

MAX_TOKENS = 16_000
DEFAULT_TIMEOUT = 60
CONNECT_TIMEOUT = 5
READ_TIMEOUT = 300

type Outcome = Literal["answered", "cut off", "declined"]
SAN_PATTERN = r"^(?:O-O(?:-O)?|[KQRBN][a-h]?[1-8]?x?[a-h][1-8]|[a-h](?:x[a-h])?(?:[2-7]|[18]=[QRBN]))[+#]?$"
SanMove = Annotated[str, Field(pattern=SAN_PATTERN)]


class ClaudeError(Exception):
    """A Claude call that produced no usable answer.

    The message is one line written for the user. The SDK exception, if any,
    is attached as the cause.
    """


class ClaudeResult(NamedTuple):
    """Claude's answer and whether it is complete.

    Attributes:
        answer: The answer text; may be partial or empty unless the outcome is
            "answered".
        outcome: Whether Claude answered fully, was cut off or declined.
    """

    answer: str
    outcome: Outcome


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


def _stop_reason_to_outcome(stop_reason: StopReason | None) -> Outcome:
    """Translate Claude's stop reason into this app's outcome."""
    match stop_reason:
        case "end_turn":
            return "answered"
        case "refusal":
            return "declined"
        case "max_tokens" | "model_context_window_exceeded":
            return "cut off"
        case "stop_sequence" | "pause_turn" | "tool_use":
            raise ClaudeError(f"Claude stopped unexpectedly ({stop_reason})")
        case None:
            raise ClaudeError("Claude's response had no stop reason")


def _call_claude[R](send: Callable[[], R], model: str) -> R:
    """Send one request to Claude, turning SDK errors into `ClaudeError`."""
    try:
        return send()
    except AuthenticationError as err:
        raise ClaudeError(
            "the Claude API rejected your API key; check ANTHROPIC_API_KEY"
        ) from err
    except PermissionDeniedError as err:
        raise ClaudeError(
            "your API key isn't allowed to make this request; check your workspace access in the Claude Console"
        ) from err
    except NotFoundError as err:
        raise ClaudeError(
            f"model '{model}' doesn't exist or isn't available to your account; check CLAUDE_MODEL"
        ) from err
    except RateLimitError as err:
        raise ClaudeError("rate or spend limit reached; try again later") from err
    except InternalServerError as err:
        raise ClaudeError(
            f"the Claude API is having problems (status {err.status_code}); try again later"
        ) from err
    except BadRequestError as err:
        reason = err.api_message
        if reason:
            raise ClaudeError(f"the Claude API rejected the request: {reason}") from err

        raise ClaudeError(
            "the Claude API rejected the request (status 400); this is likely a bug in chess-coach"
        ) from err
    except APIStatusError as err:
        raise ClaudeError(
            f"the Claude API request failed (status {err.status_code})"
        ) from err
    except APITimeoutError as err:
        raise ClaudeError("the Claude API didn't respond in time; try again") from err
    except APIConnectionError as err:
        raise ClaudeError(
            "couldn't reach the Claude API; check your internet connection"
        ) from err


def build_client(api_key: str) -> Anthropic:
    """Create a Claude client that uses only the given API key.

    Passing the key explicitly stops the SDK from falling back to other
    credentials it finds on the machine.

    Args:
        api_key: The key from settings, already unwrapped from `SecretStr`.

    Returns:
        A client to pass to `get_answer` or `get_structured_answer`.
    """
    return Anthropic(
        api_key=api_key,
        timeout=Timeout(DEFAULT_TIMEOUT, connect=CONNECT_TIMEOUT, read=READ_TIMEOUT),
    )


def get_structured_answer[M: BaseModel](
    client: Anthropic, model: str, question: str, output_format: type[M]
) -> M:
    """Ask Claude one question and get back a validated answer.

    Args:
        client: The client from `build_client`, or a fake in tests.
        model: The model ID to ask.
        question: The user's question.
        output_format: The Pydantic model the answer must match.

    Returns:
        Claude's answer as an instance of `output_format`.

    Raises:
        ClaudeError: The call failed, or Claude declined, was cut off or gave
            an answer that doesn't match `output_format`.
    """
    try:
        response = _call_claude(
            lambda: client.messages.parse(
                model=model,
                messages=[{"role": "user", "content": question}],
                max_tokens=MAX_TOKENS,
                output_format=output_format,
            ),
            model,
        )
    except ValidationError as err:
        raise ClaudeError(
            "Claude's answer was incomplete or not in the expected format; try again"
        ) from err

    outcome = _stop_reason_to_outcome(response.stop_reason)
    match outcome:
        case "cut off":
            raise ClaudeError(
                "Claude's answer was cut off before it finished; try again"
            )
        case "declined":
            raise ClaudeError("Claude declined to answer this question")
        case "answered":
            pass
        case _:
            assert_never(outcome)

    answer = response.parsed_output
    if answer is None:
        raise ClaudeError("Claude's answer contained no structured output")

    return answer


def get_answer(client: Anthropic, model: str, question: str) -> ClaudeResult:
    """Ask Claude one question.

    Args:
        client: The client from `build_client`, or a fake in tests.
        model: The model ID to ask.
        question: The user's question.

    Returns:
        The answer text and its outcome.

    Raises:
        ClaudeError: The call failed or stopped for an unexpected reason.
    """
    response = _call_claude(
        lambda: client.messages.create(
            model=model,
            messages=[{"role": "user", "content": question}],
            max_tokens=MAX_TOKENS,
        ),
        model,
    )

    outcome = _stop_reason_to_outcome(response.stop_reason)

    text = "".join(
        block.text for block in response.content if isinstance(block, TextBlock)
    )

    if outcome == "answered" and not text:
        raise ClaudeError("Claude's answer contained no text")

    return ClaudeResult(answer=text, outcome=outcome)
