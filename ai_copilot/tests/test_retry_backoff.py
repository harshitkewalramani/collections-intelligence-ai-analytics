"""Retry handling for transient provider failures (HTTP 503 and friends): bounded, jittered, Retry-After aware."""
from __future__ import annotations

import email.utils
import time

import httpx
import pytest

from collections_ai import llm


def provider(handler, sleeps: list[float], max_retries: int = 2) -> llm.OpenAICompatibleProvider:
    return llm.OpenAICompatibleProvider("k", "m", transport=httpx.MockTransport(handler),
                                        sleep=sleeps.append, max_retries=max_retries)


OK = {"choices": [{"message": {"content": "fine"}, "finish_reason": "stop"}]}


def test_503_then_success_is_retried_and_returns():
    calls, sleeps = [], []
    def handler(request):
        calls.append(1)
        return httpx.Response(503) if len(calls) < 3 else httpx.Response(200, json=OK)
    turn = provider(handler, sleeps).start("s", "u", []).send()
    assert turn.text == "fine" and len(calls) == 3 and len(sleeps) == 2


def test_retries_are_bounded_and_error_names_attempts():
    calls, sleeps = [], []
    def handler(request):
        calls.append(1)
        return httpx.Response(503)
    with pytest.raises(llm.LLMError, match=r"HTTP 503 after 3 attempts"):
        provider(handler, sleeps, max_retries=2).start("s", "u", []).send()
    assert len(calls) == 3 and len(sleeps) == 2  # no sleep after the final attempt


def test_non_retryable_status_fails_immediately():
    calls, sleeps = [], []
    def handler(request):
        calls.append(1)
        return httpx.Response(400)
    with pytest.raises(llm.LLMError, match=r"HTTP 400\.$"):
        provider(handler, sleeps).start("s", "u", []).send()
    assert len(calls) == 1 and sleeps == []


def test_retry_after_seconds_header_is_respected():
    calls, sleeps = [], []
    def handler(request):
        calls.append(1)
        return httpx.Response(503, headers={"Retry-After": "7"}) if len(calls) == 1 else httpx.Response(200, json=OK)
    provider(handler, sleeps).start("s", "u", []).send()
    assert sleeps == [7.0]


def test_retry_after_is_capped():
    assert llm.backoff_delay(0, "100000") == llm.RETRY_AFTER_CAP_SECONDS


def test_retry_after_http_date_is_parsed():
    now = time.time()
    header = email.utils.formatdate(now + 30, usegmt=True)
    assert 28 <= llm.retry_after_seconds(header, now=now) <= 31
    assert llm.retry_after_seconds(email.utils.formatdate(now - 30, usegmt=True), now=now) == 0.0


@pytest.mark.parametrize("value", [None, "", "soon", "Not a date at all"])
def test_unreadable_retry_after_falls_back_to_backoff(value):
    assert llm.retry_after_seconds(value) is None
    assert llm.BACKOFF_BASE_SECONDS / 2 <= llm.backoff_delay(0, value) <= llm.BACKOFF_BASE_SECONDS


def test_backoff_grows_exponentially_with_jitter_and_cap():
    low = [llm.backoff_delay(a, rand=lambda: 0.0) for a in range(6)]
    high = [llm.backoff_delay(a, rand=lambda: 1.0) for a in range(6)]
    assert high[:4] == [4.0, 8.0, 16.0, 32.0]
    assert low[:4] == [2.0, 4.0, 8.0, 16.0]          # jitter keeps a floor of half the ceiling
    assert max(high) == llm.BACKOFF_CAP_SECONDS       # bounded
    assert all(l < h for l, h in zip(low, high))


def test_transport_timeout_uses_the_same_backoff():
    calls, sleeps = [], []
    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json=OK)
    provider(handler, sleeps).start("s", "u", []).send()
    assert len(sleeps) == 1 and llm.BACKOFF_BASE_SECONDS / 2 <= sleeps[0] <= llm.BACKOFF_BASE_SECONDS


GOOGLE_429 = [{"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "You exceeded your current quota.",
                         "details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                                      "violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
                                     {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "34s"}]}}]


def test_google_body_retry_delay_is_respected_when_no_header():
    calls, sleeps = [], []
    def handler(request):
        calls.append(1)
        return httpx.Response(429, json=GOOGLE_429) if len(calls) == 1 else httpx.Response(200, json=OK)
    provider(handler, sleeps).start("s", "u", []).send()
    assert sleeps == [34.0]


def test_final_error_names_status_message_and_quota():
    with pytest.raises(llm.LLMError) as info:
        provider(lambda r: httpx.Response(429, json=GOOGLE_429), [], max_retries=0).start("s", "u", []).send()
    text = str(info.value)
    assert "HTTP 429 after 1 attempts" in text and "RESOURCE_EXHAUSTED" in text
    assert "PerMinute" in text and "FreeTier" in text


def test_header_takes_precedence_over_body_delay():
    calls, sleeps = [], []
    def handler(request):
        calls.append(1)
        return (httpx.Response(429, json=GOOGLE_429, headers={"Retry-After": "3"}) if len(calls) == 1
                else httpx.Response(200, json=OK))
    provider(handler, sleeps).start("s", "u", []).send()
    assert sleeps == [3.0]


def _google_429(quota_id: str) -> list:
    return [{"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded.",
                       "details": [{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
                                    "violations": [{"quotaId": quota_id}]},
                                   {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "20s"}]}}]


def test_daily_quota_stops_immediately_and_blocks_further_requests():
    calls, sleeps = [], []
    def handler(request):
        calls.append(1)
        return httpx.Response(429, json=_google_429("GenerateRequestsPerDayPerProjectPerModel-FreeTier"))
    p = provider(handler, sleeps, max_retries=3)
    with pytest.raises(llm.QuotaExhaustedError, match="daily quota"):
        p.start("s", "u", []).send()
    assert len(calls) == 1 and sleeps == [] and p.quota_exhausted   # no retry of an exhausted daily quota
    with pytest.raises(llm.QuotaExhaustedError, match="no request sent"):
        p.start("s", "u", []).send()
    assert len(calls) == 1


def test_per_minute_quota_is_retried_after_the_hinted_delay():
    calls, sleeps = [], []
    def handler(request):
        calls.append(1)
        return (httpx.Response(429, json=_google_429("GenerateRequestsPerMinutePerProjectPerModel-FreeTier"))
                if len(calls) == 1 else httpx.Response(200, json=OK))
    p = provider(handler, sleeps)
    assert p.start("s", "u", []).send().text == "fine"
    assert sleeps == [20.0] and not p.quota_exhausted


def test_quota_error_is_an_llm_error_so_the_copilot_labels_fallback():
    assert issubclass(llm.QuotaExhaustedError, llm.LLMError)


def test_eval_runner_stops_and_keeps_partial_results_on_daily_quota(monkeypatch):
    from eval import run_eval
    calls = []
    def handler(request):
        calls.append(1)
        return httpx.Response(429, json=_google_429("GenerateRequestsPerDayPerProjectPerModel-FreeTier"))
    fake = llm.OpenAICompatibleProvider("k", "m", transport=httpx.MockTransport(handler), sleep=lambda _: None)
    monkeypatch.setattr(run_eval.llm, "from_env", lambda: fake)
    result = run_eval.run("all", "llm", "challenge")
    summary = result["summary"]
    assert len(calls) == 1
    assert summary["stopped_early"] and "daily" in summary["stopped_early"]
    assert summary["questions_not_run"] > 0 and summary["total"] + summary["questions_not_run"] == 24
    assert summary["genuine_provider_responses"] == 0


def test_request_counter_includes_retries_and_statuses():
    calls, sleeps = [], []
    def handler(request):
        calls.append(1)
        return httpx.Response(503) if len(calls) == 1 else httpx.Response(200, json=OK)
    p = provider(handler, sleeps)
    p.start("s", "u", []).send()
    assert p.requests_sent == 2 and p.status_log == ["503", "200"]


def test_request_counter_records_daily_quota_and_stops():
    def handler(request):
        return httpx.Response(429, json={"error": {"status": "RESOURCE_EXHAUSTED", "message": "quota", "details": [
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
             "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}})
    p = provider(handler, [])
    with pytest.raises(llm.QuotaExhaustedError):
        p.start("s", "u", []).send()
    with pytest.raises(llm.QuotaExhaustedError):
        p.start("s", "u", []).send()
    assert p.requests_sent == 1 and p.status_log == ["429"]
