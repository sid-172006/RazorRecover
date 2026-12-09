"""Unit tests for the deterministic policy gate (no AI involved)."""
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.models import AuditEvent, ExecutionMode, FailureStatus, PaymentFailure
from app import policy


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def make_failure(db, sub="sub_1", event="evt_1", status=FailureStatus.CLASSIFIED):
    f = PaymentFailure(
        razorpay_event_id=event, razorpay_payment_id="pay_" + event, subscription_id=sub,
        execution_mode=ExecutionMode.SIMULATED, raw_payload="{}", amount=1000.0, status=status,
    )
    db.add(f)
    db.commit()
    return f


def add_event(db, failure, event_type):
    db.add(AuditEvent(payment_failure_id=failure.id, event_type=event_type, created_at=datetime.now(timezone.utc)))
    db.commit()


def test_unknown_action_is_rejected(db):
    r = policy.validate_action(db, make_failure(db), "transfer_all_funds", 1.0)
    assert not r.approved and "Unrecognized action" in r.rejection_reason


def test_low_confidence_is_rejected(db):
    r = policy.validate_action(db, make_failure(db), "retry_after_delay", policy.MIN_CONFIDENCE_TO_ACT - 0.01)
    assert not r.approved and "below the minimum" in r.rejection_reason


def test_confident_known_action_is_approved(db):
    assert policy.validate_action(db, make_failure(db), "wait_and_notify", 0.9).approved


def test_retry_budget_exhaustion(db):
    f = make_failure(db)
    for _ in range(policy.MAX_RETRIES_PER_SUBSCRIPTION):
        add_event(db, f, "action_executed")
    r = policy.validate_action(db, make_failure(db, event="evt_2"), "retry_now", 1.0)
    assert not r.approved and "Retry budget exhausted" in r.rejection_reason


def test_retry_budget_is_per_subscription(db):
    f = make_failure(db, sub="sub_A")
    for _ in range(policy.MAX_RETRIES_PER_SUBSCRIPTION):
        add_event(db, f, "action_executed")
    other = make_failure(db, sub="sub_B", event="evt_B")
    assert policy.validate_action(db, other, "retry_now", 1.0).approved


def test_notification_cooldown(db):
    f = make_failure(db)
    add_event(db, f, "customer_notified")
    r = policy.validate_action(db, make_failure(db, event="evt_2"), "request_payment_method_update", 1.0)
    assert not r.approved and "cooldown" in r.rejection_reason


def test_exhausted_subscription_is_blocked(db):
    make_failure(db, status=FailureStatus.RECOVERY_EXHAUSTED)
    r = policy.validate_action(db, make_failure(db, event="evt_2"), "wait_and_notify", 1.0)
    assert not r.approved and "recovery_exhausted" in r.rejection_reason
