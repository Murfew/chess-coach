import re

import pytest
from anthropic import (
    Anthropic,
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    NotFoundError,
    OverloadedError,
    PaymentRequiredError,
    PermissionDeniedError,
    RateLimitError,
    Timeout,
)
from anthropic.types import ContentBlock, StopReason
from fake_claude import (
    EXPLANATION,
    FAKE_API_KEY,
    FAKE_REQUEST,
    MODEL,
    ReplyWith,
    json_block,
    make_message,
    make_status_error,
    text_block,
    thinking_block,
)
from httpx2 import codes
from pydantic import ValidationError

from chess_coach.claude import (
    CONNECT_TIMEOUT,
    MAX_TOKENS,
    READ_TIMEOUT,
    ClaudeError,
    ClaudeResult,
    Outcome,
    build_client,
    get_answer,
    get_structured_answer,
)
from chess_coach.explanation import MistakeExplanation

QUESTION = "Some question..."
OVERLOADED = 529


class TestBuildClient:
    def test_sets_timeouts(self) -> None:
        client = build_client(FAKE_API_KEY)

        assert isinstance(client.timeout, Timeout)

        assert client.timeout.connect == CONNECT_TIMEOUT
        assert client.timeout.read == READ_TIMEOUT


class TestGetAnswer:
    def test_sends_request(
        self,
        reply_with: ReplyWith,
        sent_requests: list[dict[str, object]],
        client: Anthropic,
    ) -> None:
        reply_with(make_message([text_block("some answer...")], "end_turn"))

        get_answer(client, MODEL, QUESTION)

        assert len(sent_requests) == 1
        assert sent_requests[0]["model"] == MODEL
        assert sent_requests[0]["max_tokens"] == MAX_TOKENS
        assert sent_requests[0]["messages"] == [{"role": "user", "content": QUESTION}]

    def test_returns_text_after_thinking_block(
        self, reply_with: ReplyWith, client: Anthropic
    ) -> None:
        answer = "Answer to the question..."
        reply_with(
            make_message(
                [thinking_block(), text_block(answer)],
                "end_turn",
            )
        )

        result = get_answer(client, MODEL, QUESTION)

        assert result == ClaudeResult(answer=answer, outcome="answered")

    def test_answered_without_text_raises(
        self,
        reply_with: ReplyWith,
        client: Anthropic,
    ) -> None:
        reply_with(make_message([text_block("")], "end_turn"))

        with pytest.raises(ClaudeError):
            get_answer(client, MODEL, QUESTION)

    @pytest.mark.parametrize(
        ("error", "expected_fragment"),
        [
            pytest.param(
                make_status_error(
                    BadRequestError,
                    codes.BAD_REQUEST,
                ),
                "likely a bug in chess-coach",
                id="400-bad-request",
            ),
            pytest.param(
                make_status_error(
                    AuthenticationError,
                    codes.UNAUTHORIZED,
                ),
                "ANTHROPIC_API_KEY",
                id="401-bad-key",
            ),
            pytest.param(
                make_status_error(
                    PermissionDeniedError,
                    codes.FORBIDDEN,
                ),
                "workspace access",
                id="403-permission-denied",
            ),
            pytest.param(
                make_status_error(NotFoundError, codes.NOT_FOUND),
                MODEL,
                id="404-unknown-model",
            ),
            pytest.param(
                make_status_error(
                    RateLimitError,
                    codes.TOO_MANY_REQUESTS,
                ),
                "rate or spend limit",
                id="429-rate-limited",
            ),
            pytest.param(
                make_status_error(
                    InternalServerError,
                    codes.INTERNAL_SERVER_ERROR,
                ),
                "having problems (status 500)",
                id="500-server-error",
            ),
            pytest.param(
                make_status_error(
                    OverloadedError,
                    OVERLOADED,
                ),
                "having problems (status 529)",
                id="529-overloaded",
            ),
            pytest.param(
                make_status_error(
                    PaymentRequiredError,
                    codes.PAYMENT_REQUIRED,
                ),
                "request failed (status 402)",
                id="402-unhandled-status",
            ),
            pytest.param(
                APITimeoutError(FAKE_REQUEST), "didn't respond in time", id="timeout"
            ),
            pytest.param(
                APIConnectionError(request=FAKE_REQUEST),
                "couldn't reach the Claude API",
                id="no-connection",
            ),
            pytest.param(
                make_status_error(
                    BadRequestError,
                    codes.BAD_REQUEST,
                    {
                        "type": "error",
                        "error": {
                            "type": "invalid_request_error",
                            "message": "temperature is not supported for this model",
                        },
                    },
                ),
                "temperature is not supported for this model",
                id="400-with-reason",
            ),
        ],
    )
    def test_api_error_becomes_claude_error(
        self,
        reply_with: ReplyWith,
        client: Anthropic,
        error: Exception,
        expected_fragment: str,
    ) -> None:
        reply_with(error)

        with pytest.raises(ClaudeError, match=re.escape(expected_fragment)) as excinfo:
            get_answer(client, MODEL, QUESTION)

        assert excinfo.value.__cause__ is error

    @pytest.mark.parametrize(
        ("content", "stop_reason", "expected_outcome"),
        [
            pytest.param([], "refusal", "declined", id="refusal-no-text"),
            pytest.param(
                [thinking_block()], "max_tokens", "cut off", id="thinking-max-tokens"
            ),
            pytest.param(
                [text_block("")],
                "model_context_window_exceeded",
                "cut off",
                id="text-exceeded-context",
            ),
        ],
    )
    def test_incomplete_answer_keeps_outcome(
        self,
        content: list[ContentBlock],
        stop_reason: StopReason,
        expected_outcome: Outcome,
        reply_with: ReplyWith,
        client: Anthropic,
    ) -> None:
        reply_with(make_message(content, stop_reason))

        result = get_answer(client, MODEL, QUESTION)

        assert result == ClaudeResult(answer="", outcome=expected_outcome)

    @pytest.mark.parametrize(
        ("stop_reason", "expected_fragment"),
        [
            pytest.param("stop_sequence", "stop_sequence", id="stop-sequence"),
            pytest.param("pause_turn", "pause_turn", id="pause-turn"),
            pytest.param("tool_use", "tool_use", id="tool-use"),
            pytest.param(None, "no stop reason", id="no-stop-reason"),
        ],
    )
    def test_unexpected_stop_reason_raises(
        self,
        stop_reason: StopReason | None,
        expected_fragment: str,
        reply_with: ReplyWith,
        client: Anthropic,
    ) -> None:
        reply_with(make_message([text_block("Some answer...")], stop_reason))

        with pytest.raises(ClaudeError, match=expected_fragment):
            get_answer(client, MODEL, QUESTION)


class TestGetStructuredAnswer:
    def test_sends_request_with_output_config(
        self,
        reply_with: ReplyWith,
        client: Anthropic,
        sent_requests: list[dict[str, object]],
    ) -> None:
        reply_with(make_message([json_block(EXPLANATION)], "end_turn"))

        get_structured_answer(client, MODEL, QUESTION, MistakeExplanation)

        assert len(sent_requests) == 1
        assert sent_requests[0]["model"] == MODEL
        assert sent_requests[0]["max_tokens"] == MAX_TOKENS
        assert sent_requests[0]["messages"] == [{"role": "user", "content": QUESTION}]
        assert isinstance(sent_requests[0]["output_config"], dict)
        assert sent_requests[0]["output_config"]["format"]["type"] == "json_schema"
        assert sent_requests[0]["output_config"]["format"]["schema"]["required"] == [
            "move_number",
            "move_played",
            "better_move",
            "why",
        ]

    def test_returns_validated_answer(
        self,
        reply_with: ReplyWith,
        client: Anthropic,
    ) -> None:
        reply_with(make_message([json_block(EXPLANATION)], "end_turn"))

        result = get_structured_answer(client, MODEL, QUESTION, MistakeExplanation)

        assert result == MistakeExplanation.model_validate(EXPLANATION)

    @pytest.mark.parametrize(
        ("content", "stop_reason", "expected_text"),
        [
            pytest.param([], "refusal", "declined", id="refusal-no-text"),
            pytest.param(
                [json_block(EXPLANATION)],
                "refusal",
                "declined",
                id="refusal-valid-json",
            ),
            pytest.param(
                [json_block(EXPLANATION)],
                "max_tokens",
                "cut off",
                id="max-tokens-valid-json",
            ),
            pytest.param(
                [text_block('{"move_number": 12, "move_played": "Qx')],
                "max_tokens",
                "cut off",
                id="max-tokens-truncated-json",
            ),
            pytest.param(
                [text_block("Some explanation...")],
                "refusal",
                "declined",
                id="refusal-with-text",
            ),
        ],
    )
    def test_stopped_raises(
        self,
        reply_with: ReplyWith,
        client: Anthropic,
        content: list[ContentBlock],
        stop_reason: StopReason,
        expected_text: str,
    ) -> None:
        reply_with(make_message(content, stop_reason))

        with pytest.raises(ClaudeError, match=re.escape(expected_text)):
            get_structured_answer(client, MODEL, QUESTION, MistakeExplanation)

    @pytest.mark.parametrize(
        "content",
        [
            pytest.param(
                json_block(EXPLANATION | {"move_number": 0}), id="move-number-zero"
            ),
            pytest.param(
                text_block("I can't tell from this position."), id="plain-text"
            ),
        ],
    )
    def test_invalid_answer_raises(
        self, reply_with: ReplyWith, client: Anthropic, content: ContentBlock
    ) -> None:
        reply_with(make_message([content], "end_turn"))

        with pytest.raises(
            ClaudeError, match=re.escape("not in the expected format")
        ) as exc_info:
            get_structured_answer(client, MODEL, QUESTION, MistakeExplanation)

        assert isinstance(exc_info.value.__cause__, ValidationError)

    def test_answered_without_output_raises(
        self, reply_with: ReplyWith, client: Anthropic
    ) -> None:
        reply_with(make_message([thinking_block()], "end_turn"))

        with pytest.raises(ClaudeError, match=re.escape("no structured output")):
            get_structured_answer(client, MODEL, QUESTION, MistakeExplanation)

    def test_api_error_becomes_claude_error(
        self, reply_with: ReplyWith, client: Anthropic
    ) -> None:
        error = make_status_error(
            AuthenticationError,
            codes.UNAUTHORIZED,
        )
        reply_with(error)

        with pytest.raises(
            ClaudeError,
        ) as excinfo:
            get_structured_answer(client, MODEL, QUESTION, MistakeExplanation)

        assert excinfo.value.__cause__ is error
