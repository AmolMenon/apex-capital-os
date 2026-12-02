"""
APEX_LLM_MODE is the single LLM mode switch (Phase 0 closure).
"""
import pytest

from core.config import Settings, settings
from reasoning_engine.adaptive_controller import AdaptiveReasoningController
from services.llm_provider import BaseLLMProvider, DeterministicTestProvider, LLMNotConfiguredError

# Unit tier: no Postgres needed (Phase 1 Stage 1.0a test tiers, see conftest.py).
pytestmark = pytest.mark.unit


def test_adaptive_controller_uses_configured_provider_by_default(db):
    # APP_ENV=test + APEX_LLM_MODE=test (conftest) -> the deterministic test provider.
    controller = AdaptiveReasoningController(db)
    assert isinstance(controller.llm_provider, DeterministicTestProvider)


def test_adaptive_controller_injected_provider_wins(db):
    class Stub(BaseLLMProvider):
        pass

    stub = Stub()
    assert AdaptiveReasoningController(db, llm_provider=stub).llm_provider is stub


def test_legacy_mock_llm_provider_env_var_is_ignored(db, monkeypatch):
    # Previously MOCK_LLM_PROVIDER=1 selected canned output regardless of APEX_LLM_MODE.
    monkeypatch.setenv("MOCK_LLM_PROVIDER", "1")
    monkeypatch.setattr(settings, "APEX_LLM_MODE", "live")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", None)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(LLMNotConfiguredError):
        AdaptiveReasoningController(db)


def test_test_llm_mode_outside_test_env_is_not_configured(db, monkeypatch):
    monkeypatch.setenv("MOCK_LLM_PROVIDER", "1")
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "APEX_LLM_MODE", "test")
    with pytest.raises(LLMNotConfiguredError):
        AdaptiveReasoningController(db)


@pytest.mark.parametrize("mode", ["mock", "Live", "", "true"])
def test_settings_reject_unknown_llm_mode(mode):
    with pytest.raises(ValueError):
        Settings(_env_file=None, APEX_LLM_MODE=mode)


@pytest.mark.parametrize("mode", ["live", "test"])
def test_settings_accept_known_llm_modes(mode):
    assert Settings(_env_file=None, APEX_LLM_MODE=mode).APEX_LLM_MODE == mode
