"""Unit tests for the deterministic Tier-1 classifier, driven by the labeled ground-truth dataset."""
import json
import time
from pathlib import Path

import pytest

from app.classifier import classify_by_rules

DATASET = json.loads((Path(__file__).resolve().parent.parent / "scripts" / "ground_truth_dataset.json").read_text(encoding="utf-8"))
RULE_CASES = [c for c in DATASET if c["expected_classifier"] == "rule"]
AMBIGUOUS_CASES = [c for c in DATASET if c["expected_classifier"] != "rule"]


@pytest.mark.parametrize("case", RULE_CASES, ids=lambda c: c["id"])
def test_rule_cases_match_labels(case):
    result = classify_by_rules(case)
    assert result is not None, f"{case['id']} should be handled by a rule"
    assert result.category == case["ground_truth_category"]
    assert result.recommended_action == case["ground_truth_action"]
    assert result.confidence == 1.0 and result.decided_by == "rule"


@pytest.mark.parametrize("case", AMBIGUOUS_CASES, ids=lambda c: c["id"])
def test_ambiguous_cases_are_not_guessed(case):
    """Vague bank declines must return None so they are routed to the LLM, never force-classified."""
    assert classify_by_rules(case) is None


def test_dataset_split_is_12_rule_4_llm():
    assert (len(RULE_CASES), len(AMBIGUOUS_CASES)) == (12, 4)


def test_empty_and_missing_fields_do_not_crash():
    assert classify_by_rules({}) is None
    assert classify_by_rules({"error_reason": None, "error_description": None, "amount": None}) is None


def test_classification_itself_is_fast():
    """Classifier-only latency (no HTTP, DB or network). Generous bound so it is not flaky."""
    start = time.perf_counter()
    for _ in range(1000):
        for c in DATASET:
            classify_by_rules(c)
    per_call_ms = (time.perf_counter() - start) / (1000 * len(DATASET)) * 1000
    assert per_call_ms < 5
