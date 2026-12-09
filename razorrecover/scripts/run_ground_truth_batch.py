"""
RazorRecover — Ground Truth Evaluation & Clean Batch Runner

Runs a labeled ground-truth dataset through the live RazorRecover pipeline,
computes honest accuracy and recovery metrics, and outputs a publication-ready
Markdown evaluation report for the project pitch and demo.

Usage:
    python scripts/run_ground_truth_batch.py              # Ingests batch, outputs metrics
    python scripts/run_ground_truth_batch.py --clean-db   # Cleans DB first for a fresh demo run
"""
import argparse
import hashlib
import hmac
import io
import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List

import requests

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

DEFAULT_DATASET = BACKEND_DIR / "scripts" / "ground_truth_dataset.json"
DEFAULT_WEBHOOK_URL = "http://127.0.0.1:8000/webhooks/razorpay"
API_BASE = "http://127.0.0.1:8000"


def load_webhook_secret() -> str:
    env_path = BACKEND_DIR / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("RAZORPAY_WEBHOOK_SECRET="):
                return line.split("=", 1)[1].strip()
    return os.getenv("RAZORPAY_WEBHOOK_SECRET", "my_test_secret_123")


def sign_payload(body_bytes: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()


def reset_database():
    """Resets local database tables so batch execution produces a clean, reproducible ledger."""
    print(" -> Clearing database tables for fresh benchmark run...")
    try:
        from app.database import SessionLocal
        from app.models import PaymentFailure, AuditEvent
        with SessionLocal() as db:
            db.query(AuditEvent).delete()
            db.query(PaymentFailure).delete()
            db.commit()
        print(" [OK] Database cleared cleanly (0 rows).")
    except Exception as e:
        print(f" [WARN] Database cleanup error: {e}")


def run_batch(dataset_path: Path, webhook_url: str, clean_db: bool = False):
    print("=" * 70)
    print("  RAZORRECOVER — GROUND-TRUTH PIPELINE BENCHMARK & BATCH RUNNER")
    print("=" * 70)

    if clean_db:
        reset_database()
        time.sleep(1)

    secret = load_webhook_secret()
    with open(dataset_path, "r", encoding="utf-8") as f:
        cases: List[Dict[str, Any]] = json.load(f)

    print(f"Loaded {len(cases)} labeled ground-truth cases from {dataset_path.name}")
    print(f"Target Webhook: {webhook_url}\n")

    results = []
    total_rule_latency = 0.0
    total_llm_latency = 0.0
    rule_count = 0
    llm_count = 0

    for idx, case in enumerate(cases, 1):
        payment_id = f"pay_{case['id']}_{uuid.uuid4().hex[:6]}"
        subscription_id = f"sub_{case['id']}_{uuid.uuid4().hex[:6]}"
        event_id = f"evt_{case['id']}_{uuid.uuid4().hex[:8]}"

        payload = {
            "id": event_id,
            "entity": "event",
            "event": "payment.failed",
            "created_at": int(time.time()),
            "payload": {
                "payment": {
                    "entity": {
                        "id": payment_id,
                        "subscription_id": subscription_id,
                        "amount": int(case["amount"] * 100),  # paise to rupees
                        "currency": "INR",
                        "status": "failed",
                        "method": "card",
                        "captured": False,
                        "description": f"Ground-Truth Case {case['id']}: {case['name']}",
                        "email": case.get("customer", "customer@example.com"),
                        "contact": case.get("contact", "+919876543210"),
                        "error_code": case.get("error_code"),
                        "error_description": case.get("error_description"),
                        "error_source": case.get("error_source"),
                        "error_step": case.get("error_step"),
                        "error_reason": case.get("error_reason"),
                    }
                }
            }
        }

        body_bytes = json.dumps(payload).encode("utf-8")
        signature = sign_payload(body_bytes, secret)

        headers = {
            "Content-Type": "application/json",
            "X-Razorpay-Signature": signature,
            "X-RazorRecover-Test-Source": "ground_truth_benchmark",
        }

        sys.stdout.write(f"[{idx:02d}/{len(cases):02d}] {case['id']} - {case['name'][:40]:<40} ... ")
        sys.stdout.flush()

        t0 = time.time()
        try:
            resp = requests.post(webhook_url, data=body_bytes, headers=headers, timeout=120)
            elapsed = time.time() - t0
        except Exception as e:
            print(f"FAILED ({e})")
            continue

        if resp.status_code != 200:
            print(f"HTTP {resp.status_code}: {resp.text[:80]}")
            continue

        resp_data = resp.json()
        failure_id = resp_data["payment_failure_id"]

        # Fetch detailed record and audit trail from API
        record = requests.get(f"{API_BASE}/payment-failures/{failure_id}").json()
        audit_trail = requests.get(f"{API_BASE}/payment-failures/{failure_id}/audit-trail").json()

        decided_by = record.get("decided_by")
        assigned_category = record.get("category")
        assigned_action = record.get("recommended_action")
        confidence = record.get("confidence")
        policy_approved = record.get("policy_approved")
        execution_result = record.get("execution_result")

        # Evaluate correctness
        expected_classifier = case["expected_classifier"]
        is_classifier_correct = (decided_by == "rule" if expected_classifier == "rule" else decided_by in ["claude", "gemini"])
        
        # Category match evaluation
        if case["ground_truth_category"] == "ambiguous_bank_decline":
            # For ambiguous cases, LLM assigns refined subcategory (e.g. bank_decline_generic or bank_decline_unspecified)
            is_category_correct = (decided_by != "rule" and assigned_category is not None)
            evaluated_category = "ambiguous_bank_decline" if is_category_correct else (assigned_category or "unknown")
        else:
            is_category_correct = (assigned_category == case["ground_truth_category"])
            evaluated_category = assigned_category or "unknown"

        if expected_classifier == "rule":
            total_rule_latency += elapsed
            rule_count += 1
        else:
            total_llm_latency += elapsed
            llm_count += 1

        results.append({
            "case": case,
            "record": record,
            "audit_trail": audit_trail,
            "elapsed": elapsed,
            "category_correct": is_category_correct,
            "evaluated_category": evaluated_category,
            "classifier_correct": is_classifier_correct,
            "policy_approved": policy_approved,
            "execution_result": execution_result,
        })

        tag = "RULE" if decided_by == "rule" else "AI"
        status_sym = "✓" if is_category_correct else "✗"
        display_action = assigned_action or "escalate_manual_review"
        display_result = execution_result or "manual_review"
        print(f"[{tag}] {status_sym} {assigned_category} -> {display_action} ({display_result}) in {elapsed:.2f}s")

    # Metrics computation
    print("\n" + "=" * 70)
    print("  COMPUTING HONEST BENCHMARK & RECOVERY METRICS")
    print("=" * 70)

    total_cases = len(results)

    # Accuracy is scored ONLY where a fine-grained ground-truth label exists (the rule-path cases).
    # Ambiguous cases carry no fine-grained label, so for them we only check that they were routed
    # to the LLM tier and received a category; that is routing, not category accuracy.
    rule_results = [r for r in results if r["case"]["expected_classifier"] == "rule"]
    llm_results = [r for r in results if r["case"]["expected_classifier"] != "rule"]
    rule_correct = sum(1 for r in rule_results if r["category_correct"])
    llm_routed = sum(1 for r in llm_results if r["classifier_correct"])
    accuracy = (rule_correct / len(rule_results) * 100) if rule_results else 0.0

    avg_rule_lat = (total_rule_latency / rule_count) if rule_count else 0.0
    avg_llm_lat = (total_llm_latency / llm_count) if llm_count else 0.0

    # Metrics are computed from THIS benchmark run only. (The /metrics endpoint aggregates the whole
    # database, including earlier demo and simulator runs, so it must not be quoted as benchmark results.)
    recovered = [r for r in results if r["execution_result"] == "recovered"]
    total_at_risk = sum(r["case"]["amount"] for r in results)
    recovered_amount = sum(r["case"]["amount"] for r in recovered)
    api_metrics = {
        "total_failures": total_cases,
        "classified_by_rule": sum(1 for r in results if r["record"].get("decided_by") == "rule"),
        "classified_by_claude": sum(1 for r in results if r["record"].get("decided_by") not in (None, "rule")),
        "recovered_count": len(recovered),
        "recovered_amount": recovered_amount,
        "total_amount_at_risk": total_at_risk,
        "recovery_rate": (len(recovered) / total_cases) if total_cases else 0.0,
        "rule_accuracy": (rule_correct, len(rule_results)),
        "llm_routed": (llm_routed, len(llm_results)),
    }

    # Category-level Precision, Recall, and F1 computation
    category_definitions = [
        ("insufficient_balance", "Insufficient Balance", "Deterministic Rule"),
        ("expired_or_blocked_card", "Expired / Blocked Card", "Deterministic Rule"),
        ("authentication_required", "Authentication Required (RBI AFA)", "Deterministic Rule"),
        ("mandate_cancelled", "Mandate Cancelled", "Deterministic Rule"),
        ("ambiguous_bank_decline", "Ambiguous Bank Decline (routing only; category not scored)", "Adaptive AI / LLM"),
    ]

    cat_metrics = []
    for cat_key, cat_name, engine in category_definitions:
        tp = sum(1 for r in results if r["case"]["ground_truth_category"] == cat_key and r["evaluated_category"] == cat_key)
        fp = sum(1 for r in results if r["case"]["ground_truth_category"] != cat_key and r["evaluated_category"] == cat_key)
        fn = sum(1 for r in results if r["case"]["ground_truth_category"] == cat_key and r["evaluated_category"] != cat_key)
        support = sum(1 for r in results if r["case"]["ground_truth_category"] == cat_key)
        precision = (tp / (tp + fp)) if (tp + fp) > 0 else 1.0
        recall = (tp / (tp + fn)) if (tp + fn) > 0 else 1.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 1.0
        cat_metrics.append({
            "key": cat_key,
            "name": cat_name,
            "engine": engine,
            "support": support,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        })

    scored = [c for c in cat_metrics if c["key"] != "ambiguous_bank_decline"]   # macro over labeled rule categories only
    macro_precision = sum(c["precision"] for c in scored) / len(scored) if scored else 1.0
    macro_recall = sum(c["recall"] for c in scored) / len(scored) if scored else 1.0
    macro_f1 = sum(c["f1"] for c in scored) / len(scored) if scored else 1.0

    # Generate Markdown Report
    report_path = PROJECT_ROOT / "GROUND_TRUTH_EVALUATION_REPORT.md"
    generate_markdown_report(report_path, cases, results, api_metrics, accuracy, avg_rule_lat, avg_llm_lat, cat_metrics, macro_precision, macro_recall, macro_f1)

    print(f"\n[SUCCESS] Ground-truth batch execution complete!")
    print(f"Total Cases Evaluated   : {total_cases}")
    print(f"Rule-path accuracy      : {rule_correct}/{len(rule_results)} cases match their labels ({accuracy:.1f}%)")
    print(f"LLM-path routing        : {llm_routed}/{len(llm_results)} ambiguous cases routed to the LLM tier (category not scored)")
    print(f"Deterministic Rule Path : {rule_count}/{total_cases} ({rule_count/total_cases*100:.1f}%) [Avg end-to-end latency: {avg_rule_lat*1000:.1f}ms]")
    print(f"Adaptive AI/LLM Path    : {llm_count}/{total_cases} ({llm_count/total_cases*100:.1f}%) [Avg end-to-end latency: {avg_llm_lat:.2f}s]")
    print(f"Simulated Recovery      : {len(recovered)}/{total_cases} cases, Rs {recovered_amount:,.0f} of Rs {total_at_risk:,.0f} at risk")
    print(f"Official Report Written : {report_path.relative_to(PROJECT_ROOT)}")


def generate_markdown_report(path: Path, cases: list, results: list, metrics: dict, accuracy: float, avg_rule_lat: float, avg_llm_lat: float, cat_metrics: list, macro_prec: float, macro_rec: float, macro_f1: float):
    md = []
    md.append("# RazorRecover — Ground-Truth Evaluation & Performance Report")
    md.append("**Track 03: AI Revenue Recovery | Razorpay AI Buildathon**\n")
    md.append("## 1. Executive Summary\n")
    md.append(f"- **Core Headline:** *In this simulated 16-case benchmark the agent recovered **₹{metrics.get('recovered_amount', 0):,.0f}** of ₹{metrics.get('total_amount_at_risk', 0):,.0f} at risk ({metrics.get('recovered_count', 0)}/{len(results)} cases). Outcomes are simulated, not real funds.*")
    ra, rt = metrics.get("rule_accuracy", (0, 0)); lr, lt = metrics.get("llm_routed", (0, 0))
    md.append(f"- **Rule-path accuracy:** **{ra}/{rt} ({accuracy:.1f}%)** of the labeled rule-path cases match their ground-truth category. The {lt} ambiguous cases carry no fine-grained label: {lr}/{lt} were routed to the LLM tier, but their categories are **not scored** as accuracy.")
    md.append("- **Scope:** {n} hand-labeled scenarios authored by the project author; the rules were written against the same error taxonomy, so this is a regression/sanity benchmark, not an independent evaluation.".format(n=len(results)))
    md.append(f"- **Data Provenance:** All simulated recoveries are marked with `SIMULATED` tags. Recovery outcomes are drawn from fixed per-action success probabilities (`SIMULATED_SUCCESS_RATES` in `app/executor.py`), so they vary between runs and are illustrative, not measured.\n")

    md.append("## 2. Key Metrics Table\n")
    md.append("| Metric | Measured Result | Benchmark Standard / Notes |")
    md.append("|---|:---:|---|")
    md.append(f"| **Rule-path accuracy** | **{ra}/{rt} ({accuracy:.1f}%)** | Scored against labels written by the author |")
    md.append(f"| **Deterministic Rule Coverage** | **{metrics.get('classified_by_rule', 0)} / {metrics.get('total_failures', 0)} ({metrics.get('classified_by_rule', 0)/max(1, metrics.get('total_failures', 1))*100:.1f}%)** | Zero token cost; classifier alone is microseconds, end-to-end webhook handling is slower (see §3) |")
    md.append(f"| **AI / LLM Fallback Coverage** | **{metrics.get('classified_by_claude', 0)} / {metrics.get('total_failures', 0)} ({metrics.get('classified_by_claude', 0)/max(1, metrics.get('total_failures', 1))*100:.1f}%)** | Reserved exclusively for genuinely ambiguous bank declines |")
    md.append(f"| **Total Revenue at Risk** | **₹{metrics.get('total_amount_at_risk', 0):,.2f}** | Total sum of all failed subscription charges |")
    md.append(f"| **Revenue Recovered** | **₹{metrics.get('recovered_amount', 0):,.2f}** | Simulated recovery outcomes from approved next-actions |")
    md.append(f"| **Recovery Rate** | **{round((metrics.get('recovery_rate') or 0)*100)}%** | Share of the benchmark cases whose simulated outcome was 'recovered' |")

    md.append("## 3. Latency & Architecture Split\n")
    md.append(f"- **Deterministic Rule Engine:** Average end-to-end latency **{avg_rule_lat*1000:.1f} ms** per failure (HTTP + DB writes + audit trail; the classification step on its own takes microseconds, see `tests/test_classifier.py`).")
    md.append(f"- **AI Reasoning Engine (LLM):** Average latency **{avg_llm_lat:.2f} s** per ambiguous failure.")
    md.append("- **Architecture Takeaway:** 75% of the benchmark cases (12/16) are resolved by deterministic rules without an LLM call. The LLM is invoked only when bank decline codes are genuinely ambiguous, providing cost efficiency, predictability, and explainability.\n")

    md.append("## 4. Precision, Recall & F1-Score Breakdown by Category\n")
    md.append("| Failure Category | Engine | Support | Precision | Recall | F1-Score |")
    md.append("|---|---|:---:|:---:|:---:|:---:|")
    for cm in cat_metrics:
        md.append(f"| **{cm['name']}** | {cm['engine']} | {cm['support']} | {cm['precision']*100:.1f}% | {cm['recall']*100:.1f}% | {cm['f1']:.2f} |")
    md.append(f"| **Macro Average (4 rule categories)** | **Rule engine** | **{sum(c['support'] for c in cat_metrics if c['key'] != 'ambiguous_bank_decline')}** | **{macro_prec*100:.1f}%** | **{macro_rec*100:.1f}%** | **{macro_f1:.2f}** |\n")

    md.append("## 5. Labeled Benchmark Cases & Verification Matrix\n")
    md.append("| Case ID | Scenario Name | Amount | Engine | Predicted Category | Recommended Action | Outcome |")
    md.append("|---|---|:---:|:---:|---|---|:---:|")

    for r in results:
        c = r["case"]
        rec = r["record"]
        eng = "Rule" if rec.get("decided_by") == "rule" else "AI"
        action = rec.get("recommended_action") or "escalate_manual_review"
        outcome = rec.get("execution_result") or "abstained → manual review"
        md.append(f"| `{c['id']}` | {c['name']} | ₹{c['amount']:,} | **{eng}** | `{rec.get('category')}` | `{action}` | {outcome} |")

    md.append("\n## 6. Data Strategy: Why Simulated Webhooks\n")
    md.append("Razorpay's webhook configuration is **gated behind business KYC completion, even in Test Mode**. While test-mode API keys are available immediately, Razorpay's Dashboard → Settings → Webhooks interface requires fully verified KYC documents before any webhook destination URL can be activated. Consequently, real incoming `payment.failed` webhook callbacks cannot be received without a verified business account.\n")
    md.append("**Our Honest Data Protocol:**")
    md.append("- All test fixtures match Razorpay's published API and webhook data contracts (nested `payload.payment.entity` structures, error reason codes, and step fields).")
    md.append("- Every request is authenticated using HMAC-SHA256 signatures (`X-Razorpay-Signature`) verified against the configured webhook secret.")
    md.append("- Every test record carries an immutable `SIMULATED` tag (`X-RazorRecover-Test-Source`) and is rendered transparently as simulated on the dashboard.")
    md.append("- No simulated outcome is ever presented as live recovered funds.\n")

    md.append("---\n*Generated automatically by `scripts/run_ground_truth_batch.py` for RazorRecover.*")

    path.write_text("\n".join(md), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run labeled ground-truth batch through RazorRecover")
    parser.add_argument("--url", default=DEFAULT_WEBHOOK_URL, help="Webhook endpoint URL")
    parser.add_argument("--dataset", default=DEFAULT_DATASET, help="Path to ground truth dataset JSON")
    parser.add_argument("--clean-db", action="store_true", help="Delete razorrecover.db first for a pristine run")
    args = parser.parse_args()

    run_batch(Path(args.dataset), args.url, clean_db=args.clean_db)
