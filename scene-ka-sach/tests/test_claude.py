"""Claude provider: wiring, budget guard, refusal handling — with a fake SDK client (no network)."""
from types import SimpleNamespace as NS
import pytest
from agents import llm
from core import budget


class FakeStream:
    def __init__(self, msg): self.msg = msg
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def get_final_message(self): return self.msg


def _fake(monkeypatch, msg, seen):
    import anthropic

    class FakeClient:
        def __init__(self, **kw):
            self.beta = NS(messages=NS(stream=lambda **k: (seen.update(k), FakeStream(msg))[1]))
    monkeypatch.setattr(anthropic, "Anthropic", FakeClient)
    monkeypatch.setenv("SSK_LLM_PROVIDER", "claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")


def _msg(text, stop="end_turn"):
    return NS(content=[NS(type="thinking", thinking=""), NS(type="text", text=text)], stop_reason=stop,
              stop_details=None, usage=NS(input_tokens=1000, output_tokens=500))


def test_claude_disabled_until_cap_approved(monkeypatch):
    from core import config
    seen = {}
    _fake(monkeypatch, _msg('{"a": 1}'), seen)
    b = dict(config.budget()); b["per_service_cap_inr"] = dict(b["per_service_cap_inr"], claude=0)
    monkeypatch.setattr(budget, "cfg", lambda: b)
    with pytest.raises(budget.BudgetExceeded):
        llm.complete("script_long", "sys", "prompt")
    assert not seen  # no paid call was made


def test_claude_call_parses_json_and_records_cost(monkeypatch):
    from core import config
    seen = {}
    _fake(monkeypatch, _msg('```json\n{"a": 1}\n```'), seen)
    b = dict(config.budget()); b["per_service_cap_inr"] = dict(b["per_service_cap_inr"], claude=500)
    monkeypatch.setattr(config, "budget", lambda: b)
    monkeypatch.setattr(budget, "cfg", lambda: b)
    r = llm.complete("script_long", "sys", "prompt")
    assert r.data == {"a": 1} and r.cost_inr > 0
    assert seen["model"] == "claude-opus-5-5" and seen["output_config"] == {"effort": "high"}
    assert seen["fallbacks"] == "default"
    assert budget.spent("claude") > 0


def test_claude_refusal_is_llmrefused(monkeypatch):
    from core import config
    seen = {}
    _fake(monkeypatch, _msg("", stop="refusal"), seen)
    b = dict(config.budget()); b["per_service_cap_inr"] = dict(b["per_service_cap_inr"], claude=500)
    monkeypatch.setattr(budget, "cfg", lambda: b)
    with pytest.raises(llm.LLMRefused):
        llm.complete("script_long", "sys", "prompt")


def test_claude_failure_falls_back_to_gemini(monkeypatch):
    """No Claude credits / cap -> the call goes to Gemini instead of stopping the run."""
    seen = {}
    _fake(monkeypatch, _msg('{"a": 1}'), seen)          # claude cap is 0 in default test budget? force it:
    from core import config
    b = dict(config.budget()); b["per_service_cap_inr"] = dict(b["per_service_cap_inr"], claude=0, gemini=500)
    monkeypatch.setattr(budget, "cfg", lambda: b)
    monkeypatch.setenv("GEMINI_API_KEY", "test")

    class R:
        status_code = 200
        def json(self):
            return {"candidates": [{"content": {"parts": [{"text": '{"g": 2}'}]}, "finishReason": "STOP"}],
                    "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5}}
    monkeypatch.setattr(llm, "request", lambda *a, **k: R())
    monkeypatch.setattr(llm, "_pace", lambda: None)
    assert llm.complete("seo_long", "sys", "prompt").data == {"g": 2}
