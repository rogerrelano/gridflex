import json, time
from datetime import datetime, timedelta
from gridstress import signing
from gridflex_agent import GridFlexAgent


def _payload(valid_min=45, age_min=0, nonce="gf-100"):
    now = datetime.utcnow()
    p = {"generated_at": (now - timedelta(minutes=age_min)).isoformat() + "Z",
         "valid_until": (now + timedelta(minutes=valid_min)).isoformat() + "Z", "x": 1}
    p["security"] = signing.sign(p, nonce, "k")
    return p


def test_sign_verify_and_tamper():
    p = _payload()
    assert signing.verify(p, "k") and not signing.verify(p, "bad")
    p["x"] = 2
    assert not signing.verify(p, "k")


def test_unsigned_when_no_key(monkeypatch):
    monkeypatch.delenv("GRIDFLEX_HMAC_KEY", raising=False)
    assert signing.sign({"a": 1}, "n")["signed"] is False


def test_agent_rejects_expired_and_replayed():
    a = GridFlexAgent(secret_key="k")
    assert a.check_fresh(_payload(nonce="gf-200"))
    assert not a.check_fresh(_payload(valid_min=-5, nonce="gf-300"))      # expired
    assert not a.check_fresh(_payload(age_min=300, nonce="gf-400"))       # too old
    assert not a.check_fresh(_payload(nonce="gf-100"))                    # older nonce than last accepted


def test_agent_clamps_to_contract():
    a = GridFlexAgent(connection_mw=500, firm_mw=200, contracted_mw=450, dry_run=True)
    a.execute_ramp(500.0, "t")
    assert a.current_allocated_mw <= 450.0
