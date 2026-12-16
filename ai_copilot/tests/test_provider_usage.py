"""Malformed provider metadata and provider failures (audit F10). Mocked transports only; no network, no cost."""
from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from collections_ai import agent, llm
from test_llm import copilot_with, openai_provider, text

FINAL = {"role": "assistant", "content": "[ABSTAIN] no evidence"}


def body(usage, message=FINAL):
    payload = {"choices": [{"message": message, "finish_reason": "stop"}]}
    if usage is not _MISSING:
        payload["usage"] = usage
    return httpx.Response(200, json=payload)


_MISSING = object()


@pytest.mark.parametrize("usage", [
    _MISSING, None, "broken", 42, [], {"prompt_tokens": "10", "completion_tokens": "5"},
    {"prompt_tokens": -1, "completion_tokens": 5}, {"prompt_tokens": 1.5, "completion_tokens": 5},
    {"prompt_tokens": True, "completion_tokens": 5}, {"prompt_tokens": None},
    {"prompt_tokens": {"nested": 10}, "completion_tokens": [5]},
])
def test_malformed_usage_gives_unknown_tokens_not_a_crash(usage):
    turn = openai_provider(lambda r: body(usage)).start("s", "q", []).send()
    assert turn.text.startswith("[ABSTAIN]")
    assert turn.input_tokens is None and turn.cost_usd is None


def test_valid_usage_is_kept_and_unexpected_extra_fields_are_ignored():
    usage = {"prompt_tokens": 10, "completion_tokens": 5, "prompt_tokens_details": {"cached_tokens": 3}, "x": "y"}
    turn = openai_provider(lambda r: body(usage)).start("s", "q", []).send()
    assert (turn.input_tokens, turn.output_tokens) == (10, 5)
    assert turn.cost_usd is None  # no configured price: unknown, not zero


def test_whole_float_token_counts_are_accepted():
    turn = openai_provider(lambda r: body({"prompt_tokens": 10.0, "completion_tokens": 5.0})).start("s", "q", []).send()
    assert (turn.input_tokens, turn.output_tokens) == (10, 5)


def test_configured_price_needs_known_tokens(monkeypatch):
    monkeypatch.setenv("LLM_PRICE_IN", "1")
    monkeypatch.setenv("LLM_PRICE_OUT", "2")
    assert llm.estimate_cost("m", 1_000_000, 1_000_000) == pytest.approx(3.0)
    assert llm.estimate_cost("m", None, 10) is None
    monkeypatch.setenv("LLM_PRICE_IN", "not a number")
    assert llm.estimate_cost("m", 10, 10) is None


@pytest.mark.parametrize("payload", [
    "a string body", [], {"choices": "x"}, {"choices": ["not an object"]},
    {"choices": [{"message": FINAL | {"tool_calls": {}}}]},  # empty mapping is not a list of calls
])
def test_malformed_provider_bodies_are_normalised(payload):
    provider = openai_provider(lambda r: httpx.Response(200, json=payload))
    with pytest.raises(llm.LLMError):
        provider.start("s", "q", []).send()


def test_non_json_body_is_normalised():
    provider = openai_provider(lambda r: httpx.Response(200, content=b"<html>"))
    with pytest.raises(llm.LLMError, match="non-JSON"):
        provider.start("s", "q", []).send()


@pytest.mark.parametrize("status,retried", [(401, False), (403, False), (429, True), (503, True)])
def test_http_failures_are_normalised_and_only_transient_ones_retried(status, retried):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(status)

    with pytest.raises(llm.LLMError, match=f"HTTP {status}"):
        openai_provider(handler, max_retries=2).start("s", "q", []).send()
    assert len(calls) == (3 if retried else 1)


def test_network_failure_is_normalised():
    def handler(request):
        raise httpx.ConnectError("no route", request=request)

    with pytest.raises(llm.LLMError, match="ConnectError"):
        openai_provider(handler, max_retries=1).start("s", "q", []).send()


def test_refusal_is_preserved():
    turn = openai_provider(lambda r: body({"prompt_tokens": 1, "completion_tokens": 1},
                                          {"refusal": "declined", "content": None})).start("s", "q", []).send()
    assert turn.stop_reason == "refusal"


# ---------------------------------------------------------------- full copilot boundary
@pytest.mark.parametrize("usage", ["broken", None, _MISSING, {"prompt_tokens": "x"}])
def test_copilot_survives_malformed_usage(con, usage):
    # Audit reproduction: usage='broken' used to raise AttributeError out of Copilot.ask.
    answer = agent.Copilot(openai_provider(lambda r: body(usage)), con=con).ask("Give gross recovery in June 2026")
    assert answer.status in ("answered", "abstain", "clarify", "refused", "error")
    assert answer.usage["input_tokens"] is None and answer.usage["cost_usd"] is None


@pytest.mark.parametrize("failure", [
    lambda r: httpx.Response(401), lambda r: httpx.Response(429), lambda r: httpx.Response(200, json="x"),
    lambda r: (_ for _ in ()).throw(httpx.ConnectError("down", request=r)),
])
def test_copilot_falls_back_to_labelled_rules_on_provider_failure(con, failure):
    answer = agent.Copilot(openai_provider(failure, max_retries=0), con=con).ask("Give gross recovery in June 2026")
    assert answer.mode == agent.MODE_DETERMINISTIC
    assert "fallback" in answer.warnings[0] and answer.status == "answered"
    assert answer.usage["cost_usd"] is None


def test_copilot_reports_a_model_refusal(con):
    provider = openai_provider(lambda r: body({"prompt_tokens": 1, "completion_tokens": 1},
                                              {"refusal": "declined", "content": None}))
    assert agent.Copilot(provider, con=con).ask("Give gross recovery in June 2026").status == "refused"


@pytest.mark.parametrize("usage", [None, SimpleNamespace(input_tokens="10", output_tokens=5),
                                   SimpleNamespace(output_tokens=5), SimpleNamespace(input_tokens=-3, output_tokens=5)])
def test_anthropic_malformed_usage_is_unknown(con, usage):
    response = SimpleNamespace(content=[text("[ABSTAIN] No evidence.")], stop_reason="end_turn",
                               model="claude-opus-5-5", usage=usage)
    bot, _ = copilot_with(con, response)
    answer = bot.ask("What are the board minutes?")
    assert answer.usage["input_tokens"] is None and answer.usage["cost_usd"] is None


def test_anthropic_unexpected_response_shape_falls_back(con):
    bot, _ = copilot_with(con, SimpleNamespace(content=None, stop_reason="end_turn", model="m", usage=None))
    answer = bot.ask("Give gross recovery in June 2026")
    assert answer.mode == agent.MODE_DETERMINISTIC and "fallback" in answer.warnings[0]
