import pytest
from core import budget, control


def test_budget_guard_blocks_over_cap():
    budget.record("gemini", "x", 1, "tokens", 1199.0)
    with pytest.raises(budget.BudgetExceeded):
        budget.guard("gemini", 5.0)          # per-service cap 1200
    budget.guard("elevenlabs", 1.0)          # other service still fine


def test_disabled_service_refused():
    with pytest.raises(budget.BudgetExceeded):
        budget.guard("gemini_image", 3.0)    # cap 0 => needs approval


def test_elevenlabs_overage_only_beyond_plan():
    assert budget.elevenlabs_cost(5000) == 0
    budget.record("elevenlabs", "tts", 99_000, "chars", 0)
    assert budget.elevenlabs_cost(5000) > 0


def test_emergency_stop_blocks_everything():
    control.set("emergency_stop", "1")
    with pytest.raises(control.Stopped):
        control.check("anything")
    control.set("emergency_stop", "0")
    control.set("paused", "1")
    with pytest.raises(control.Stopped):
        control.check("anything")


def test_autonomous_requires_config_and_runtime():
    control.set("autonomous_publishing", "1")
    assert control.autonomous_enabled() is False   # settings.yaml autonomous: false
