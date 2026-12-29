"""complete() is the only code in the project that calls a model.

OpenRouter is the normal route, and every request to it carries the [routing] settings of config/models.toml.
The Claude API is the fallback when OpenRouter itself is unavailable, and a gateway of its own for comparisons.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import Decimal

import anthropic
import httpx2 as httpx
import jsonschema

from engine.settings import env, model_settings

log = logging.getLogger(__name__)

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
READ_TIMEOUT, CONNECT_TIMEOUT = 30, 5  # seconds without any data
DEADLINE = 60  # seconds for a whole reply. OpenRouter sends keep-alive lines, so a read timeout alone may never fire
MAX_TOKENS = 8_000  # includes thinking

# Dollars per million tokens for direct Claude API calls: input, cache write, cache read, output.
# From https://platform.claude.com/docs/en/about-claude/pricing on 2026-12-28. OpenRouter reports its own cost.
# The cache write price is the one for 5 minutes. The configured fallback needs a line here, and a test checks that.
CLAUDE_PRICES = {
    "claude-sonnet-5-6": (Decimal(2), Decimal("2.5"), Decimal("0.1"), Decimal(10)),
    "claude-opus-5-6": (Decimal(4), Decimal(5), Decimal("0.2"), Decimal(20)),
}

# Routing accepts only providers that support every parameter sent, so sending an effort to one of these finds none.
WITHOUT_EFFORT = ("meta-llama/",)

# Trouble at OpenRouter itself. A rejected key, an unpaid bill or no provider that meets the privacy settings is not
# in this list, because going around those would hide a problem or weaken a rule.
USE_FALLBACK_FOR = {"connection", "timeout", "rate_limited", "unavailable"}

_transport: httpx.BaseTransport | None = None  # replaced by tests and by the stand-in, see engine/standin.py


@dataclass(frozen=True)
class Completion:
    data: dict  # the reply, checked against the schema
    gateway: str
    model_requested: str
    model_served: str | None
    provider_served: str | None
    generation_id: str | None
    stop_reason: str | None
    input_tokens: int | None
    cached_tokens: int | None
    output_tokens: int | None
    reasoning_tokens: int | None
    cost_usd: Decimal | None  # None if it is unknown, never zero for that
    started_at: datetime
    first_token_at: datetime | None
    completed_at: datetime


class ModelError(Exception):
    """No usable reply. error_class is stored with the answer. partial holds what was still billed or measured."""

    def __init__(self, error_class: str, detail: str = "", partial: Completion | None = None) -> None:
        super().__init__(f"{error_class}: {detail}" if detail else error_class)
        self.error_class = error_class
        self.partial = partial


def supports_effort(model: str) -> bool:
    return not model.startswith(WITHOUT_EFFORT)


def set_transport(transport: httpx.BaseTransport | None) -> None:
    global _transport
    _transport = transport


def get_transport() -> httpx.BaseTransport | None:
    return _transport


def complete(
    messages: list[dict[str, str]],
    model: str,
    schema: dict,
    *,
    effort: str | None = None,
    gateway: str = "openrouter",
    allow_fallback: bool = True,
    max_tokens: int = MAX_TOKENS,
    deadline: float | None = None,
) -> Completion:
    """Ask one model for one JSON object that follows schema.

    messages are {"role", "content"} pairs, and a "system" message may come first.
    Set allow_fallback to False in an evaluation, so that a run never mixes two models.
    deadline is the number of seconds a whole reply may take, DEADLINE if left out.
    """
    deadline = deadline or DEADLINE
    if gateway == "claude":
        return _claude(messages, model, schema, effort, max_tokens, deadline)
    try:
        return _openrouter(messages, model, schema, effort, max_tokens, deadline)
    except ModelError as error:
        if not (allow_fallback and error.error_class in USE_FALLBACK_FOR and env("ANTHROPIC_API_KEY")):
            raise
    return replace(_claude(messages, model_settings().fallback, schema, effort, max_tokens, deadline), model_requested=model)


def _parse(text: str, schema: dict, partial: Completion) -> Completion:
    try:
        data = json.loads(text)
        jsonschema.validate(data, schema)
    except (ValueError, jsonschema.ValidationError) as error:
        # The reply may repeat the question, so its text is not put into the error.
        raise ModelError("invalid_output", type(error).__name__, partial) from None
    return replace(partial, data=data)


# OpenRouter --------------------------------------------------------------------------------------------------------

def _openrouter_error(status: int, partial: Completion | None = None) -> ModelError:
    classes = {
        400: "bad_request", 401: "auth", 402: "payment", 403: "forbidden", 404: "no_provider", 408: "timeout",
        429: "rate_limited", 503: "no_provider",
    }
    return ModelError(classes.get(status, "unavailable" if status >= 500 else "bad_request"), f"HTTP {status}", partial)


def _timeout(deadline: float) -> httpx.Timeout:
    return httpx.Timeout(min(deadline, READ_TIMEOUT), connect=min(deadline, CONNECT_TIMEOUT))


def _openrouter(
    messages: list[dict], model: str, schema: dict, effort: str | None, max_tokens: int, deadline: float
) -> Completion:
    key = env("OPENROUTER_API_KEY")
    if not key:
        raise ModelError("not_configured", "OPENROUTER_API_KEY is not set")
    body = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "stream": True,
        "response_format": {
            "type": "json_schema", "json_schema": {"name": "reply", "strict": True, "schema": schema},
        },
        "provider": dict(model_settings().routing),
    }
    if effort and supports_effort(model):
        body["reasoning"] = {"effort": effort}

    started = datetime.now(UTC)
    ends_at = time.monotonic() + deadline
    first_token = None
    parts: list[str] = []
    seen: dict = {}
    usage: dict = {}
    finish = None
    error_code = None

    def so_far() -> Completion:
        details = usage.get("completion_tokens_details") or {}
        cost = usage.get("cost")
        return Completion(
            data={}, gateway="openrouter", model_requested=model, model_served=seen.get("model"),
            provider_served=seen.get("provider"), generation_id=seen.get("id"), stop_reason=finish,
            input_tokens=usage.get("prompt_tokens"),
            cached_tokens=(usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
            output_tokens=usage.get("completion_tokens"), reasoning_tokens=details.get("reasoning_tokens"),
            cost_usd=None if cost is None else Decimal(str(cost)),
            started_at=started, first_token_at=first_token, completed_at=datetime.now(UTC),
        )

    try:
        with (
            httpx.Client(timeout=_timeout(deadline), transport=_transport) as client,
            client.stream("POST", OPENROUTER_URL, json=body, headers={"Authorization": f"Bearer {key}"}) as reply,
        ):
            if reply.status_code != 200:
                raise _openrouter_error(reply.status_code)
            for line in reply.iter_lines():
                if time.monotonic() > ends_at:
                    raise ModelError("timeout", f"no complete reply in {deadline} seconds", so_far())
                if not line.startswith("data:"):
                    continue  # blank lines and keep-alive comments
                payload = line.removeprefix("data:").strip()
                if payload == "[DONE]":
                    break
                event = json.loads(payload)
                seen.update({k: event[k] for k in ("id", "model", "provider") if event.get(k)})
                usage = event.get("usage") or usage
                if event.get("error"):
                    error_code = event["error"].get("code")
                for choice in event.get("choices") or []:
                    if text := (choice.get("delta") or {}).get("content"):
                        first_token = first_token or datetime.now(UTC)
                        parts.append(text)
                    finish = choice.get("finish_reason") or finish
    except httpx.TimeoutException as error:
        raise ModelError("timeout", type(error).__name__, so_far()) from None
    except httpx.HTTPError as error:
        raise ModelError("connection", type(error).__name__, so_far()) from None
    except json.JSONDecodeError:
        raise ModelError("unavailable", "the stream could not be read", so_far()) from None

    if error_code is not None or finish == "error":
        raise _openrouter_error(error_code if isinstance(error_code, int) else 502, so_far())
    if finish == "length":
        raise ModelError("truncated", "", so_far())
    if finish == "content_filter":
        raise ModelError("model_refusal", "", so_far())
    if finish is None:
        raise ModelError("connection", "the stream ended early", so_far())
    return _parse("".join(parts), schema, so_far())


# Claude API --------------------------------------------------------------------------------------------------------

def _claude_cost(model: str, usage: anthropic.types.Usage) -> Decimal | None:
    """None if the price is unknown. Never zero, because the call was billed."""
    if model not in CLAUDE_PRICES:
        log.warning("no price is known for %s, so the cost of this call is stored as unknown", model)
        return None
    prices = CLAUDE_PRICES[model]
    counts = (usage.input_tokens, usage.cache_creation_input_tokens or 0, usage.cache_read_input_tokens or 0,
              usage.output_tokens)
    return sum(price * count for price, count in zip(prices, counts, strict=True)) / 1_000_000


def _claude(
    messages: list[dict], model: str, schema: dict, effort: str | None, max_tokens: int, deadline: float
) -> Completion:
    key = env("ANTHROPIC_API_KEY")
    if not key:
        raise ModelError("not_configured", "ANTHROPIC_API_KEY is not set")
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    output = {"format": {"type": "json_schema", "schema": schema}}
    if effort:
        output["effort"] = effort
    started = datetime.now(UTC)
    ends_at = time.monotonic() + deadline
    first_token = None
    try:
        with (
            anthropic.DefaultHttpxClient(transport=_transport) as http,
            anthropic.Anthropic(api_key=key, http_client=http, timeout=_timeout(deadline), max_retries=1).messages.stream(
                model=model, max_tokens=max_tokens, system=system or anthropic.omit,
                messages=[m for m in messages if m["role"] != "system"], output_config=output,
            ) as stream,
        ):
            for event in stream:
                if event.type == "text" and first_token is None:
                    first_token = datetime.now(UTC)
                if time.monotonic() > ends_at:
                    raise ModelError("timeout", f"no complete reply in {deadline} seconds")
            message = stream.get_final_message()
    except anthropic.APITimeoutError:
        raise ModelError("timeout") from None
    except anthropic.APIConnectionError:
        raise ModelError("connection") from None
    except anthropic.RateLimitError:
        raise ModelError("rate_limited") from None
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        raise ModelError("auth") from None
    except anthropic.APIStatusError as error:
        kind = "bad_request" if 400 <= error.status_code < 500 else "unavailable"
        raise ModelError(kind, f"HTTP {error.status_code}") from None

    usage = message.usage
    details = getattr(usage, "output_tokens_details", None)
    result = Completion(
        data={}, gateway="claude", model_requested=model, model_served=message.model, provider_served="anthropic",
        generation_id=message.id, stop_reason=message.stop_reason,
        input_tokens=usage.input_tokens + (usage.cache_creation_input_tokens or 0) + (usage.cache_read_input_tokens or 0),
        cached_tokens=usage.cache_read_input_tokens or 0, output_tokens=usage.output_tokens,
        reasoning_tokens=getattr(details, "thinking_tokens", None), cost_usd=_claude_cost(model, usage),
        started_at=started, first_token_at=first_token, completed_at=datetime.now(UTC),
    )
    errors = {"max_tokens": "truncated", "refusal": "model_refusal", "schema_enforcement_failed": "invalid_output"}
    if message.stop_reason in errors:
        raise ModelError(errors[message.stop_reason], "", result)
    return _parse("".join(b.text for b in message.content if b.type == "text"), schema, result)
