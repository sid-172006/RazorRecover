# RazorRecover — Ground-Truth Evaluation & Performance Report
**Track 03: AI Revenue Recovery | Razorpay AI Buildathon**

## 1. Executive Summary

> **Revision note:** the previous version of this report quoted database-wide aggregates (₹2,15,645 recovered, 22 subscriptions, 31 retries avoided, 12.0 s time-to-recovery). Those came from the `/metrics` endpoint, which also counts earlier demo and simulator runs, so they did not describe this 16-case benchmark. The figures below are derived only from the 16 cases in the table in §5.

- **Core Headline:** *In this simulated 16-case benchmark the agent recovered **₹86,148** of ₹1,14,848 at risk (9 of 16 cases). Outcomes are simulated (see §6), not real funds.*
- **Rule-path accuracy:** **12/12 (100%)** of the labeled rule-path cases match their ground-truth category. The 4 ambiguous cases carry no fine-grained label: 4/4 were routed to the LLM tier, but their categories are **not scored** as accuracy.
- **Scope:** 16 hand-labeled scenarios authored by the project author; the rules were written against the same error taxonomy, so this is a regression/sanity benchmark, not an independent evaluation.
- **Data Provenance:** All simulated recoveries are marked with `SIMULATED` tags. Recovery outcomes are drawn from fixed per-action success probabilities (`SIMULATED_SUCCESS_RATES` in `app/executor.py`), so they vary between runs and are illustrative, not measured.

## 2. Key Metrics Table

| Metric | Result | Notes |
|---|:---:|---|
| **Rule-path accuracy** | **12/12 (100.0%)** | Scored against labels written by the author |
| **Deterministic Rule Coverage** | **12 / 16 (75.0%)** | Zero token cost; the classifier alone takes ~1 µs (`tests/test_classifier.py`), end-to-end webhook handling is slower (see §3) |
| **AI / LLM Fallback Coverage** | **4 / 16 (25.0%)** | Reserved for ambiguous bank declines |
| **Total Revenue at Risk** | **₹1,14,848** | Sum of the 16 failed charges |
| **Simulated Revenue Recovered** | **₹86,148 (75.0% by value)** | 9 of 16 cases (56.3% by count); simulated outcomes |

## 3. Latency & Architecture Split

- **Deterministic Rule Engine:** Average end-to-end latency **161.3 ms** per failure (HTTP + DB writes + audit trail; the classification step alone takes microseconds, see `tests/test_classifier.py`).
- **AI Reasoning Engine (LLM):** Average latency **3.63 s** per ambiguous failure.
- **Architecture Takeaway:** 75% of the benchmark cases (12/16) are resolved by deterministic rules without an LLM call. The LLM is invoked only when bank decline codes are genuinely ambiguous, providing cost efficiency, predictability, and explainability.

## 4. Precision, Recall & F1-Score Breakdown by Category

| Failure Category | Engine | Support | Precision | Recall | F1-Score |
|---|---|:---:|:---:|:---:|:---:|
| **Insufficient Balance** | Deterministic Rule | 3 | 100.0% | 100.0% | 1.00 |
| **Expired / Blocked Card** | Deterministic Rule | 4 | 100.0% | 100.0% | 1.00 |
| **Authentication Required (RBI AFA)** | Deterministic Rule | 3 | 100.0% | 100.0% | 1.00 |
| **Mandate Cancelled** | Deterministic Rule | 2 | 100.0% | 100.0% | 1.00 |
| **Ambiguous Bank Decline** (routing only; category not scored) | Adaptive AI / LLM | 4 | n/a | n/a | n/a |
| **Macro Average (4 rule categories)** | **Rule engine** | **12** | **100.0%** | **100.0%** | **1.00** |

## 5. Labeled Benchmark Cases & Verification Matrix

| Case ID | Scenario Name | Amount | Engine | Predicted Category | Recommended Action | Outcome |
|---|---|:---:|:---:|---|---|:---:|
| `gt_01` | Salary account month-end balance dip | ₹1,200 | **Rule** | `insufficient_balance` | `wait_and_notify` | recovered |
| `gt_02` | Low balance on debit mandate auto-debit | ₹2,500 | **Rule** | `insufficient_balance` | `wait_and_notify` | recovered |
| `gt_03` | Micro-SaaS monthly recurring low balance | ₹499 | **Rule** | `insufficient_balance` | `wait_and_notify` | recovered |
| `gt_04` | Expired corporate credit card on file | ₹4,500 | **Rule** | `expired_or_blocked_card` | `request_payment_method_update` | recovered |
| `gt_05` | Expired personal debit card renewal lag | ₹1,999 | **Rule** | `expired_or_blocked_card` | `request_payment_method_update` | recovered |
| `gt_06` | Customer hotlisted card due to suspicion | ₹3,200 | **Rule** | `expired_or_blocked_card` | `request_payment_method_update` | unresolved |
| `gt_07` | Bank fraud-prevention card restriction | ₹1,500 | **Rule** | `expired_or_blocked_card` | `request_payment_method_update` | unresolved |
| `gt_08` | RBI AFA high-value subscription mandate hurdle (₹16,500) | ₹16,500 | **Rule** | `authentication_required` | `customer_reapproval` | unresolved |
| `gt_09` | Annual enterprise cloud tier requiring OTP/AFA (₹28,000) | ₹28,000 | **Rule** | `authentication_required` | `customer_reapproval` | recovered |
| `gt_10` | High value commercial insurance premium (₹45,000) | ₹45,000 | **Rule** | `authentication_required` | `customer_reapproval` | recovered |
| `gt_11` | User revoked e-mandate from netbanking portal | ₹900 | **Rule** | `mandate_cancelled` | `request_reauthorisation` | unresolved |
| `gt_12` | Revoked autopay mandate on UPI subscription | ₹1,500 | **Rule** | `mandate_cancelled` | `request_reauthorisation` | recovered |
| `gt_13` | Generic bank decline without reason code (Ambiguous case 1) | ₹950 | **AI** | `bank_transient_decline` | `retry_after_delay` | recovered |
| `gt_14` | Unspecified gateway authorization decline (Ambiguous case 2) | ₹2,100 | **AI** | `bank_transient_decline` | `retry_after_delay` | failed |
| `gt_15` | Intermittent bank switch timeout (Ambiguous case 3) | ₹1,100 | **AI** | `bank_transient_decline` | `retry_after_delay` | failed |
| `gt_16` | Transient gateway processing hiccup (Ambiguous case 4) | ₹3,400 | **AI** | `bank_transient_decline` | `retry_after_delay` | failed |

## 6. Data Strategy: Why Simulated Webhooks

Razorpay's webhook configuration is **gated behind business KYC completion, even in Test Mode**. While test-mode API keys are available immediately, Razorpay's Dashboard → Settings → Webhooks interface requires fully verified KYC documents before any webhook destination URL can be activated. Consequently, real incoming `payment.failed` webhook callbacks cannot be received without a verified business account.

**Our Honest Data Protocol:**
- All test fixtures match Razorpay's published API and webhook data contracts (nested `payload.payment.entity` structures, error reason codes, and step fields).
- Every request is authenticated using HMAC-SHA256 signatures (`X-Razorpay-Signature`) verified against the configured webhook secret.
- Every test record carries an immutable `SIMULATED` tag (`X-RazorRecover-Test-Source`) and is rendered transparently as simulated on the dashboard.
- No simulated outcome is ever presented as live recovered funds.

---
*Generated automatically by `scripts/run_ground_truth_batch.py` for RazorRecover.*