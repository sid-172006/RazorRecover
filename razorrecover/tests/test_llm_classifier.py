"""The LLM tier must never fabricate a decision: with Gemini unavailable the case goes to manual review."""
import pytest

from app import llm_classifier

FIELDS = {"amount": 950, "error_code": "GATEWAY_ERROR", "error_description": "Payment was declined by the customer's bank.",
          "error_source": "customer", "error_step": "payment_authorization", "error_reason": None}


@pytest.fixture(autouse=True)
def no_key_no_network(monkeypatch, tmp_path):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("RAZORRECOVER_DEMO_FALLBACK", raising=False)
    monkeypatch.setattr(llm_classifier, "_env_path", tmp_path / "missing.env")   # ignore any real .env


def test_unavailable_llm_returns_none_not_a_guess():
    assert llm_classifier.classify_with_claude(FIELDS) is None


def test_demo_fallback_is_opt_in_and_labelled(monkeypatch):
    monkeypatch.setenv("RAZORRECOVER_DEMO_FALLBACK", "1")
    d = llm_classifier.classify_with_claude(FIELDS)
    assert d is not None and d.source == "demo_fallback" and "DEMO FALLBACK" in d.reason


def test_decision_rejects_actions_outside_allowed_set():
    with pytest.raises(ValueError):
        llm_classifier.ClaudeDecision(category="x", confidence=0.9, recommended_action="refund_everyone", reason="r")


def test_decision_rejects_out_of_range_confidence():
    with pytest.raises(ValueError):
        llm_classifier.ClaudeDecision(category="x", confidence=1.5, recommended_action="retry_now", reason="r")
