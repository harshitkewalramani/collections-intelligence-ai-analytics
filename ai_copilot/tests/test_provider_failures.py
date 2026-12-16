import json
import httpx
import pytest
from collections_ai import llm, agent
from test_llm import openai_provider, openai_reply, copilot_with, reply, tool_use

@pytest.mark.parametrize('message',[[],{'tool_calls':{}},{'tool_calls':[{}]},{'content':{'unexpected':'shape'}}])
def test_malformed_responses_are_normalized(message):
    # Empty dict tool_calls is an empty value, use nonempty invalid shape below.
    if message == {'tool_calls':{}}: message={'tool_calls':{'bad':True}}
    provider=openai_provider(lambda request:openai_reply(message))
    with pytest.raises(llm.LLMError):provider.start('s','q',[]).send()

def test_bad_argument_json_can_be_reported_to_model():
    response={'tool_calls':[{'id':'a','function':{'name':'run_sql','arguments':'['}}]}
    turn=openai_provider(lambda r:openai_reply(response)).start('s','q',[]).send()
    assert turn.tool_calls[0].input == {'_invalid_json':True}

def test_explicit_refusal_is_preserved():
    turn=openai_provider(lambda r:openai_reply({'refusal':'declined','content':None})).start('s','q',[]).send()
    assert turn.stop_reason=='refusal'

def test_failure_fallback_is_labelled(con):
    provider=openai_provider(lambda r:httpx.Response(503),max_retries=0)
    answer=agent.Copilot(provider,con=con).ask('Give gross recovery in June')
    assert answer.mode==agent.MODE_DETERMINISTIC and 'fallback' in answer.warnings[0]
    assert answer.usage['cost_usd'] is None

def test_anthropic_has_no_implicit_model_fallback(con):
    bot,fake=copilot_with(con,reply(tool_use('submit_answer',{'status':'abstain','text':'No evidence.'})))
    bot.ask('What are the board minutes?')
    assert 'fallbacks' not in fake.requests[0] and 'betas' not in fake.requests[0]

def test_provider_requires_explicit_model(monkeypatch):
    monkeypatch.setattr(llm.config,'load_env_file',lambda:None)
    monkeypatch.setenv('LLM_PROVIDER','gemini');monkeypatch.setenv('GEMINI_API_KEY','test-only')
    monkeypatch.delenv('LLM_MODEL',raising=False)
    with pytest.raises(llm.LLMError,match='LLM_MODEL'):llm.from_env()

def test_unknown_cost_is_not_a_bill(monkeypatch):
    monkeypatch.delenv('LLM_PRICE_IN',raising=False);monkeypatch.delenv('LLM_PRICE_OUT',raising=False)
    assert llm.estimate_cost('claude-opus-5-5',100,20) is None
