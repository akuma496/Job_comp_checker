import logging

import anthropic

from config import settings

logger = logging.getLogger(__name__)

_client: anthropic.Anthropic | None = None

# The SDK retries 429s, 5xx, connection errors and timeouts itself, with backoff.
_SDK_MAX_RETRIES = 3
_REQUEST_TIMEOUT_SECONDS = 180


class TruncatedResponseError(RuntimeError):
    """Claude hit max_tokens, so the tool input is incomplete and must not be saved."""


def _get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(
            api_key=settings.anthropic_api_key,
            max_retries=_SDK_MAX_RETRIES,
            timeout=_REQUEST_TIMEOUT_SECONDS,
        )
    return _client


def call_claude_tool(
    system_prompt: str,
    user_prompt: str,
    tool_name: str,
    tool_description: str,
    input_schema: dict,
    max_tokens: int = 2048,
) -> dict:
    """Force Claude to respond via a single structured tool call and return its `input` dict.

    Using tool-use instead of free-text parsing means we get reliable JSON back
    instead of having to regex/parse a text response.

    Raises TruncatedResponseError when the answer was cut off at max_tokens: a
    truncated tool input looks valid but is missing items, so it is never returned."""
    client = _get_client()
    tool = {"name": tool_name, "description": tool_description, "input_schema": input_schema}

    response = client.messages.create(
        model=settings.claude_model,
        max_tokens=max_tokens,
        system=system_prompt,
        messages=[{"role": "user", "content": user_prompt}],
        tools=[tool],
        tool_choice={"type": "tool", "name": tool_name},
    )
    usage = response.usage
    logger.info(
        "claude call tool=%s input_tokens=%d output_tokens=%d stop_reason=%s",
        tool_name,
        usage.input_tokens,
        usage.output_tokens,
        response.stop_reason,
    )
    if response.stop_reason == "max_tokens":
        raise TruncatedResponseError(f"{tool_name} response was cut off at max_tokens={max_tokens}")
    for block in response.content:
        if block.type == "tool_use" and block.name == tool_name:
            return block.input
    raise RuntimeError(f"Claude response did not include a {tool_name} tool call")
