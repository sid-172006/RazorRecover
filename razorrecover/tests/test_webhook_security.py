import hashlib
import hmac

from app.webhook_security import verify_signature

SECRET = "test_secret"
BODY = b'{"event":"payment.failed"}'


def sign(body, secret=SECRET):
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_valid_signature_accepted():
    assert verify_signature(BODY, sign(BODY), SECRET)


def test_tampered_body_rejected():
    assert not verify_signature(BODY + b" ", sign(BODY), SECRET)


def test_wrong_secret_rejected():
    assert not verify_signature(BODY, sign(BODY, "other"), SECRET)


def test_missing_signature_or_secret_rejected():
    assert not verify_signature(BODY, "", SECRET)
    assert not verify_signature(BODY, sign(BODY), "")
