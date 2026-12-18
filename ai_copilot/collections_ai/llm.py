"""Provider-independent LLM access with tool calling.

Two adapters: Anthropic (official SDK) and any OpenAI-compatible chat completions endpoint
(OpenAI, Gemini's compatibility endpoint, Ollama). A Conversation hides the message-format
differences. Nothing here decides what data may be sent; agent.py redacts before calling.
"""
from __future__ import annotations

import json
import logging
import os
import random
import time
from email.utils import parsedate_to_datetime
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

import httpx

from . import config

log = logging.getLogger(__name__)

DEFAULT_ANTHROPIC_MODEL = "claude-opus-5-5"
# Costs are unknown unless explicit independently checked price overrides are supplied.
KNOWN_PRICES: dict[str, tuple[float,float]] = {}
RETRYABLE_STATUS = {408, 409, 429, 500, 502, 503, 504, 529}
BACKOFF_BASE_SECONDS = 4.0   # first retry waits 2-4 s, then 4-8 s, 8-16 s ...
BACKOFF_CAP_SECONDS = 60.0
RETRY_AFTER_CAP_SECONDS = 120.0  # never wait longer than this, even if the provider asks


def retry_after_seconds(value: str | None, now: float | None = None) -> float | None:
    """Parse a Retry-After header (delta seconds or HTTP date); None when absent or unreadable."""
    if not value:
        return None
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            return None
        if when is None:
            return None
        seconds = when.timestamp() - (time.time() if now is None else now)
    return max(0.0, seconds)


def provider_error_details(response: httpx.Response) -> tuple[str, str | None]:
    """Short provider error summary and any body retry hint (Google sends RetryInfo.retryDelay, e.g. "34s")."""
    try:
        body = response.json()
    except ValueError:
        return "", None
    if isinstance(body, list) and body:
        body = body[0]
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return "", None
    parts = [str(error.get("status") or ""), str(error.get("message") or "")[:200]]
    retry_delay = None
    for detail in error.get("details") or []:
        if not isinstance(detail, dict):
            continue
        if str(detail.get("retryDelay") or "").endswith("s"):
            retry_delay = str(detail["retryDelay"])[:-1]
        for violation in detail.get("violations") or []:
            if isinstance(violation, dict) and violation.get("quotaId"):
                parts.append(f"quota {violation['quotaId']}")
    return " | ".join(part for part in parts if part), retry_delay


def backoff_delay(attempt: int, retry_after: str | None = None,
                  rand: Callable[[], float] = random.random) -> float:
    """Delay before retry number attempt+1: honour Retry-After (capped), else capped exponential backoff with jitter."""
    hinted = retry_after_seconds(retry_after)
    if hinted is not None:
        return min(hinted, RETRY_AFTER_CAP_SECONDS)
    ceiling = min(BACKOFF_CAP_SECONDS, BACKOFF_BASE_SECONDS * 2 ** attempt)
    return ceiling * (0.5 + 0.5 * rand())  # "equal jitter": spread retries but keep a floor
# Anthropic models that reject tool_choice "any"/"tool" with HTTP 400.
FORCED_TOOL_CHOICE_REJECTED = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-1", "claude-fable-5-2",
                               "claude-mythos-5-1", "claude-mythos-5-2")


class LLMError(RuntimeError):
    """Configuration or provider failure. The message never contains credentials."""


class QuotaExhaustedError(LLMError):
    """The provider reported an exhausted daily quota. No further requests are sent from this provider object."""



@dataclass
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class Turn:
    text: str
    tool_calls: list[ToolCall]
    stop_reason: str
    input_tokens: int | None  # None when the provider did not report a usable count
    output_tokens: int | None
    latency_s: float
    model: str
    cost_usd: float | None = None


class Conversation(Protocol):
    def send(self) -> Turn: ...
    def add_tool_results(self, results: list[tuple[str, str, bool]]) -> None: ...
    def final_only(self) -> None: ...


class Provider(Protocol):
    name: str
    model: str
    def start(self, system: str, user: str, tools: list[ToolSpec]) -> Conversation: ...


def token_count(value: Any) -> int | None:
    """A token count from provider metadata, or None when it is missing or not a non-negative whole number."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float) and value.is_integer() and value >= 0:
        return int(value)
    return None


def _sum_tokens(*values: Any) -> int | None:
    counts = [token_count(v) for v in values]
    return None if any(c is None for c in counts) else sum(counts)


def estimate_cost(model: str, input_tokens: int | None, output_tokens: int | None) -> float | None:
    """An estimate from explicitly configured prices only. Unknown prices or token counts give None, never 0."""
    if token_count(input_tokens) is None or token_count(output_tokens) is None:
        return None
    env_in, env_out = os.getenv("LLM_PRICE_IN"), os.getenv("LLM_PRICE_OUT")
    try:
        price = (float(env_in), float(env_out)) if env_in and env_out else KNOWN_PRICES.get(model)
    except ValueError:
        return None
    if price is None:
        return None
    return (input_tokens * price[0] + output_tokens * price[1]) / 1_000_000


# ---------------------------------------------------------------- Anthropic
class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str, model: str = DEFAULT_ANTHROPIC_MODEL, timeout: float = 60.0,
                 max_retries: int = 2, effort: str = "medium", max_tokens: int = 8000, client: Any = None) -> None:
        if client is None:
            import anthropic

            client = anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=max_retries)
        self.client, self.model, self.effort, self.max_tokens = client, model, effort, max_tokens

    def start(self, system: str, user: str, tools: list[ToolSpec]) -> Conversation:
        return _AnthropicConversation(self, system, user, tools)


class _AnthropicConversation:
    def __init__(self, provider: AnthropicProvider, system: str, user: str, tools: list[ToolSpec]) -> None:
        self.p, self.system = provider, system
        self.tools = [{"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in tools]
        self.messages: list[dict[str, Any]] = [{"role": "user", "content": user}]

    def final_only(self) -> None:
        self.tools = [tool for tool in self.tools if tool["name"] == "submit_answer"]

    def send(self) -> Turn:
        started = time.perf_counter()
        request: dict[str, Any] = {
            "model": self.p.model, "max_tokens": self.p.max_tokens, "system": self.system,
            "tools": self.tools, "messages": self.messages,
        }
        if any(t["name"] == "submit_answer" for t in self.tools):
            # Forced tool choice returns HTTP 400 on newer models; they get "auto" and the prompt requires submit_answer.
            forced_ok = not self.p.model.startswith(FORCED_TOOL_CHOICE_REJECTED)
            request["tool_choice"] = {"type": "any" if forced_ok else "auto"}
        if "haiku-4" not in self.p.model:
            request["output_config"] = {"effort": self.p.effort}
        try:
            response = self.p.client.beta.messages.create(**request)
        except Exception as exc:  # SDK errors are normalised; the SDK already retried retryable ones
            status = getattr(exc, "status_code", None)
            raise LLMError(f"Anthropic request failed: {type(exc).__name__}" + (f" (HTTP {status})" if status else "")) from exc
        try:
            content = list(response.content)
            text = "".join(b.text for b in content if b.type == "text")
            calls = [ToolCall(b.id, b.name, dict(b.input)) for b in content if b.type == "tool_use"]
            stop_reason, model = str(response.stop_reason or ""), str(getattr(response, "model", "") or self.p.model)
        except (AttributeError, TypeError, ValueError) as exc:
            raise LLMError("Anthropic response had an unexpected shape.") from exc
        # Content goes back unchanged: thinking blocks must be replayed as received.
        self.messages.append({"role": "assistant", "content": content})
        usage = getattr(response, "usage", None)
        tokens_in = _sum_tokens(getattr(usage, "input_tokens", None),
                                getattr(usage, "cache_read_input_tokens", 0) or 0,
                                getattr(usage, "cache_creation_input_tokens", 0) or 0)
        tokens_out = token_count(getattr(usage, "output_tokens", None))
        return Turn(text=text, tool_calls=calls, stop_reason=stop_reason, input_tokens=tokens_in,
                    output_tokens=tokens_out, latency_s=time.perf_counter() - started, model=model,
                    cost_usd=estimate_cost(model, tokens_in, tokens_out))

    def add_tool_results(self, results: list[tuple[str, str, bool]]) -> None:
        # All results of one assistant turn belong in a single user message.
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": i, "content": content, "is_error": is_error}
            for i, content, is_error in results]})


# ---------------------------------------------------------------- OpenAI-compatible
class OpenAICompatibleProvider:
    name = "openai-compatible"

    def __init__(self, api_key: str, model: str, base_url: str = "https://api.openai.com/v1",
                 timeout: float = 60.0, max_retries: int = 2, transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.model, self.max_retries, self.sleep = model, max_retries, sleep
        self.min_interval = 0.0
        self.last_request = 0.0
        self.quota_exhausted = False  # set on a per-day quota 429; later calls fail locally without a request
        self.requests_sent = 0  # HTTP requests actually sent, retries included (usage evidence)
        self.status_log: list[str] = []  # one entry per sent request: HTTP status or transport error name
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.client = httpx.Client(base_url=base_url.rstrip("/"), headers=headers, timeout=timeout, transport=transport)

    def post(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.quota_exhausted:
            raise QuotaExhaustedError("Daily provider quota exhausted earlier in this run; no request sent.")
        for attempt in range(self.max_retries + 1):
            delay = self.min_interval - (time.monotonic() - self.last_request)
            if delay > 0:
                self.sleep(delay)
            self.last_request = time.monotonic()
            retry_after = None
            self.requests_sent += 1
            try:
                response = self.client.post("/chat/completions", json=payload)
            except httpx.TransportError as exc:  # includes timeouts
                self.status_log.append(type(exc).__name__)
                if attempt == self.max_retries:
                    raise LLMError(f"Request failed after {attempt + 1} attempts: {type(exc).__name__}") from exc
                log.warning("Provider transport error (%s); retry %d of %d", type(exc).__name__, attempt + 1, self.max_retries)
            else:
                self.status_log.append(str(response.status_code))
                if response.status_code < 400:
                    try:
                        return response.json()
                    except ValueError as exc:
                        raise LLMError("Provider returned a non-JSON response.") from exc
                detail, body_delay = provider_error_details(response)
                if response.status_code == 429 and "PerDay" in detail:
                    # Retrying an exhausted daily quota cannot succeed and only burns requests.
                    self.quota_exhausted = True
                    raise QuotaExhaustedError(f"Provider returned HTTP 429 (daily quota exhausted). {detail}")
                if response.status_code not in RETRYABLE_STATUS or attempt == self.max_retries:
                    suffix = f" after {attempt + 1} attempts" if response.status_code in RETRYABLE_STATUS else ""
                    raise LLMError(f"Provider returned HTTP {response.status_code}{suffix}."
                                   + (f" {detail}" if detail else ""))
                retry_after = response.headers.get("retry-after") or body_delay
                log.warning("Provider returned HTTP %d (%s); retry %d of %d", response.status_code,
                            detail or "no detail", attempt + 1, self.max_retries)
            self.sleep(backoff_delay(attempt, retry_after))
        raise LLMError("unreachable")

    def start(self, system: str, user: str, tools: list[ToolSpec]) -> Conversation:
        return _OpenAIConversation(self, system, user, tools)


class _OpenAIConversation:
    def __init__(self, provider: OpenAICompatibleProvider, system: str, user: str, tools: list[ToolSpec]) -> None:
        self.p = provider
        self.tools = [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                        "parameters": t.input_schema}} for t in tools]
        self.messages: list[dict[str, Any]] = [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def final_only(self) -> None:
        self.tools = [tool for tool in self.tools if tool["function"]["name"] == "submit_answer"]

    def send(self) -> Turn:
        started = time.perf_counter()
        payload = {"model": self.p.model, "messages": self.messages}
        if self.tools:
            payload["tools"] = self.tools
            if any(t["function"]["name"] == "submit_answer" for t in self.tools):
                payload["tool_choice"] = "required"
        body = self.p.post(payload)
        if not isinstance(body, dict):
            raise LLMError("Provider response is not an object.")
        try:
            choice = body["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("Provider response had no message.") from exc
        if not isinstance(choice, dict):
            raise LLMError("Provider choice is not an object.")
        if not isinstance(message,dict):
            raise LLMError("Provider message is not an object.")
        content = message.get("content")
        if content is not None and not isinstance(content,str):
            raise LLMError("Provider text content has an unsupported shape.")
        calls = []
        raw_calls = message.get("tool_calls")
        raw_calls = [] if raw_calls is None else raw_calls
        if not isinstance(raw_calls, list):  # includes an empty mapping, which used to pass as "no calls"
            raise LLMError("Provider tool calls are not a list.")
        for call in raw_calls:
            try:
                identifier, function = call["id"], call["function"]
                name, raw = function["name"], function.get("arguments") or "{}"
                if not isinstance(identifier,str) or not isinstance(name,str) or not isinstance(raw,str):
                    raise TypeError()
            except (KeyError,TypeError,AttributeError) as exc:
                raise LLMError("Provider returned a malformed tool call.") from exc
            try: arguments = json.loads(raw)
            except json.JSONDecodeError: arguments = {"_invalid_json":True}
            if not isinstance(arguments,dict): arguments = {"_invalid_json":True}
            calls.append(ToolCall(identifier,name,arguments))
        self.messages.append(message)
        usage = body.get("usage")
        usage = usage if isinstance(usage, dict) else {}  # missing, null or malformed usage: counts are unknown
        tokens_in, tokens_out = token_count(usage.get("prompt_tokens")), token_count(usage.get("completion_tokens"))
        finish = choice.get("finish_reason")
        return Turn(text=message.get("content") or "", tool_calls=calls,
                    stop_reason="refusal" if message.get("refusal") else finish if isinstance(finish, str) else "",
                    input_tokens=tokens_in, output_tokens=tokens_out,
                    latency_s=time.perf_counter() - started, model=self.p.model,
                    cost_usd=estimate_cost(self.p.model, tokens_in, tokens_out))

    def add_tool_results(self, results: list[tuple[str, str, bool]]) -> None:
        self.messages.extend({"role": "tool", "tool_call_id": i, "content": content} for i, content, _ in results)


# ---------------------------------------------------------------- factory
def _configured_model() -> str:
    model = os.getenv("LLM_MODEL", "").strip()
    if not model:
        raise LLMError("Set LLM_MODEL explicitly after verifying provider availability and permitted quota.")
    return model


def from_env() -> Provider | None:
    """Return the configured provider, or None when no LLM is configured (deterministic mode)."""
    config.load_env_file()
    name = os.getenv("LLM_PROVIDER", "").strip().lower()
    if not name:
        return None
    timeout = float(os.getenv("LLM_TIMEOUT_SECONDS", "60"))
    retries = int(os.getenv("LLM_MAX_RETRIES", "2"))
    if name == "anthropic":
        key = os.getenv("ANTHROPIC_API_KEY", "")
        if not key:
            raise LLMError("LLM_PROVIDER=anthropic but ANTHROPIC_API_KEY is not set.")
        return AnthropicProvider(key, _configured_model(), timeout, retries,
                                 os.getenv("LLM_EFFORT", "medium"))
    if name == "openai":
        model = os.getenv("LLM_MODEL", "")
        if not model:
            raise LLMError("LLM_PROVIDER=openai requires LLM_MODEL.")
        return OpenAICompatibleProvider(os.getenv("OPENAI_API_KEY", ""), model,
                                        os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"), timeout, retries)
    if name == "gemini":
        key = os.getenv("GEMINI_API_KEY", "")
        if not key:
            raise LLMError("LLM_PROVIDER=gemini requires GEMINI_API_KEY in the local .env file.")
        provider = OpenAICompatibleProvider(key, _configured_model(),
            "https://generativelanguage.googleapis.com/v1beta/openai", timeout, retries)
        provider.name = "gemini"
        provider.min_interval = float(os.getenv("LLM_REQUEST_INTERVAL_SECONDS", "6"))
        return provider
    raise LLMError(f"Unknown LLM_PROVIDER '{name}'. Use 'anthropic', 'openai' or 'gemini'.")
