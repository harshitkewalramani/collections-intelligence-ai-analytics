"""Provider adapters and the LLM tool loop, with mocked transports. No network, no cost."""
import json
from types import SimpleNamespace

import httpx
import pytest

from collections_ai import agent, llm, privacy

TOOL = llm.ToolSpec("t", "d", {"type": "object", "properties": {}})


def openai_reply(message, finish="stop"):
    return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": finish}],
                                     "usage": {"prompt_tokens": 10, "completion_tokens": 5}})


def openai_provider(handler, **kwargs):
    return llm.OpenAICompatibleProvider("k", "m", transport=httpx.MockTransport(handler), sleep=lambda _: None, **kwargs)


def test_openai_tool_call_round_trip():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        if len(seen) == 1:
            return openai_reply({"role": "assistant", "content": None, "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "t", "arguments": '{"a": 1}'}}]}, "tool_calls")
        return openai_reply({"role": "assistant", "content": "done"})

    chat = openai_provider(handler).start("sys", "hi", [TOOL])
    first = chat.send()
    assert first.tool_calls[0].input == {"a": 1} and first.input_tokens == 10
    chat.add_tool_results([("c1", "result", False)])
    assert chat.send().text == "done"
    assert seen[1]["messages"][-1] == {"role": "tool", "tool_call_id": "c1", "content": "result"}


def test_retries_then_succeeds_and_gives_up():
    attempts = []

    def flaky(request):
        attempts.append(1)
        return httpx.Response(529) if len(attempts) < 3 else openai_reply({"role": "assistant", "content": "ok"})

    assert openai_provider(flaky).start("s", "u", []).send().text == "ok"
    with pytest.raises(llm.LLMError, match="HTTP 500"):
        openai_provider(lambda r: httpx.Response(500), max_retries=1).start("s", "u", []).send()
    with pytest.raises(llm.LLMError, match="HTTP 401"):
        openai_provider(lambda r: httpx.Response(401)).start("s", "u", []).send()


def test_timeout_is_reported():
    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(llm.LLMError, match="ReadTimeout"):
        openai_provider(slow, max_retries=1).start("s", "u", []).send()


def test_from_env_without_provider_is_deterministic(monkeypatch):
    monkeypatch.setattr(llm.config, "load_env_file", lambda: None)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    assert llm.from_env() is None
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(llm.LLMError):
        llm.from_env()


class FakeAnthropic:
    """Stands in for anthropic.Anthropic: replays scripted responses and records requests."""

    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **request):
        self.requests.append(json.loads(json.dumps(request, default=lambda o: o.__dict__)))
        return self.responses.pop(0)


def reply(*blocks, stop="end_turn"):
    return SimpleNamespace(content=list(blocks), stop_reason=stop, model="claude-opus-5-5",
                           usage=SimpleNamespace(input_tokens=100, output_tokens=20))


def text(value):
    return SimpleNamespace(type="text", text=value)


def tool_use(name, arguments, call_id="u1"):
    return SimpleNamespace(type="tool_use", id=call_id, name=name, input=arguments)


def copilot_with(con, *responses):
    fake = FakeAnthropic(*responses)
    return agent.Copilot(llm.AnthropicProvider("k", client=fake), con=con), fake


















def test_structured_redaction_preserves_business_amounts():
    alias = privacy.Pseudonymiser()
    payload = {"denominator": 9540816713.99, "phone": "9540816713", "id": "ACC0000001"}
    hidden = alias.hide_payload(payload)
    assert hidden["denominator"] == payload["denominator"]
    assert hidden["phone"] == "[phone removed]" and hidden["id"] == "ACCOUNT_REF_1"
    assert json.loads(json.dumps(hidden))["denominator"] == payload["denominator"]


def test_known_private_names_are_redacted_locally(monkeypatch):
    monkeypatch.setattr(privacy, "_private_names", lambda: frozenset({"test person"}))
    assert "Test Person" not in privacy.Pseudonymiser().hide("Ask Test Person about the report")
















def test_model_sql_must_aggregate_and_be_safe(con):
    for sql in ("SELECT account_id, amount FROM payments", "DELETE FROM payments"):
        bot, fake = copilot_with(con, reply(tool_use("run_sql", {"sql": sql}), stop="tool_use"),
                                 reply(text("[ABSTAIN] Not allowed.")))
        answer = bot.ask("show me rows")
        assert answer.status == "abstain" and answer.trace[0]["ok"] is False
        assert fake.requests[1]["messages"][-1]["content"][0]["is_error"] is True


def test_loop_is_bounded(con):
    call = reply(tool_use("graph_query", {"query": "campaign_call_match"}), stop="tool_use")
    bot, _ = copilot_with(con, *[call] * agent.MAX_STEPS)
    assert bot.ask("loop").status == "error"


def test_structured_final_status_is_preserved(con):
    bot, _ = copilot_with(con, reply(tool_use("submit_answer", {"status": "abstain", "text": "No employee records are available."})))
    answer = bot.ask("Do we have board meeting minutes?")
    assert answer.status == "abstain" and answer.mode.startswith("LLM")
    assert answer.trace[-1] == {"tool": "submit_answer", "ok": True}


def test_missing_status_cannot_silently_be_answered(con):
    bot, _ = copilot_with(con, reply(text("No employment data is available.")))
    assert bot.ask("Do we have board meeting minutes?").status == "error"


def test_invalid_final_can_be_corrected(con):
    bot, _ = copilot_with(con,
        reply(tool_use("submit_answer", {"status": [], "text": "bad"})),
        reply(tool_use("submit_answer", {"status": "clarify", "text": "Which conversion definition?"})))
    answer = bot.ask("How should the request be interpreted?")
    assert answer.status == "clarify" and not answer.trace[0]["ok"]


def test_no_evidence_cannot_be_presented_as_factual(con):
    bot, _ = copilot_with(con, reply(tool_use("submit_answer", {"status": "answered", "text": "The policy was approved."})))
    assert bot.ask("What happened at the board meeting?").status == "abstain"


def test_tool_metadata_requires_human_review(con):
    bot, _ = copilot_with(con,
        reply(tool_use("pilot_design", {})),
        reply(tool_use("submit_answer", {"status": "answered", "text": "A randomized pilot is proposed."})))
    assert bot.ask("Design an experiment").needs_human_review


def test_parallel_tool_batch_has_a_total_budget(con):
    calls = [tool_use("calculate_metric", {"metric_id": "targeted_accounts"}, str(n)) for n in range(agent.MAX_TOOL_CALLS + 1)]
    bot, _ = copilot_with(con, reply(*calls))
    answer = bot.ask("Report targeting reach")
    assert answer.status == "error" and not answer.sql and not answer.trace
