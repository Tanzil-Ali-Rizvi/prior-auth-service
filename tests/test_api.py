from __future__ import annotations

import logging
import uuid

import pytest
from conftest import make_bundle
from fastapi.testclient import TestClient


def test_submit_and_fetch(client: TestClient) -> None:
    r = client.post("/v1/prior-auth", json=make_bundle())
    assert r.status_code == 201
    assert r.json()["outcome"] == "approved"
    got = client.get("/v1/prior-auth/req-001")
    assert got.status_code == 200 and got.json()["auth_number"] == r.json()["auth_number"]


def test_unknown_request_is_404(client: TestClient) -> None:
    assert client.get("/v1/prior-auth/nope").status_code == 404


def test_request_id_header(client: TestClient) -> None:
    # No header sent: response carries a generated UUID.
    r = client.get("/health")
    assert r.status_code == 200
    rid = r.headers["X-Request-ID"]
    uuid.UUID(rid)

    # A short caller-supplied value is echoed back.
    r = client.get("/health", headers={"X-Request-ID": "abc-123"})
    assert r.headers["X-Request-ID"] == "abc-123"

    # A value of exactly 64 characters is echoed back unchanged.
    r = client.get("/health", headers={"X-Request-ID": "y" * 64})
    assert r.headers["X-Request-ID"] == "y" * 64

    # An over-long value is replaced with a generated UUID.
    r = client.get("/health", headers={"X-Request-ID": "x" * 65})
    rid = r.headers["X-Request-ID"]
    assert rid != "x" * 65
    uuid.UUID(rid)

    # Error responses carry the header too.
    r = client.get("/v1/prior-auth/nope")
    assert r.status_code == 404
    rid = r.headers["X-Request-ID"]
    uuid.UUID(rid)


def test_unhandled_500_carries_request_id() -> None:
    # A route that raises an unhandled exception returns 500; the request-id
    # middleware (outside the error handler) must still attach X-Request-ID.
    from fastapi import FastAPI

    from priorauth.api import RequestIdMiddleware

    inner = FastAPI()

    @inner.get("/boom")
    def boom() -> None:
        raise RuntimeError("kaboom")

    client = TestClient(RequestIdMiddleware(inner), raise_server_exceptions=False)
    r = client.get("/boom")
    assert r.status_code == 500
    rid = r.headers["X-Request-ID"]
    uuid.UUID(rid)


def test_request_id_with_unsafe_chars_is_replaced(client: TestClient) -> None:
    # A value containing a space is not echoed; a generated UUID is returned instead.
    r = client.get("/health", headers={"X-Request-ID": "abc 123"})
    rid = r.headers["X-Request-ID"]
    assert rid != "abc 123"
    uuid.UUID(rid)

    # A value containing a newline-like character is likewise replaced.
    r = client.get("/health", headers={"X-Request-ID": "abc\n123"})
    rid = r.headers["X-Request-ID"]
    assert rid != "abc\n123"
    uuid.UUID(rid)


def test_bad_bundle_is_422_with_safe_message(client: TestClient) -> None:
    b = make_bundle()
    b["entry"].pop(0)
    r = client.post("/v1/prior-auth", json=b)
    assert r.status_code == 422
    assert "Patient" in r.json()["detail"]


def test_duplicate_submission_is_409(client: TestClient) -> None:
    assert client.post("/v1/prior-auth", json=make_bundle()).status_code == 201
    assert client.post("/v1/prior-auth", json=make_bundle()).status_code == 409


def test_audit_trail_has_no_phi(client: TestClient) -> None:
    client.post("/v1/prior-auth", json=make_bundle(therapy_weeks=2))
    events = client.get("/v1/audit").json()
    assert len(events) == 1
    assert events[0]["reason_codes"] == ["CONSERVATIVE_THERAPY"]
    text = str(events)
    assert "UHC123456789" not in text and "1970-04-12" not in text


def test_policies_listed(client: TestClient) -> None:
    ids = [p["id"] for p in client.get("/v1/policies").json()]
    assert ids == ["RAD-001", "ORT-002", "PHM-003", "DME-004", "REH-005"]


def test_whitespace_code_is_rejected(client: TestClient) -> None:
    # Service code consisting only of whitespace should be rejected as missing.
    b = make_bundle(code="   ")
    r = client.post("/v1/prior-auth", json=b)
    assert r.status_code == 422
    assert "Claim.item.productOrService must be a CPT or HCPCS code" in r.json()["detail"]


def test_code_with_spaces_matches_policy(client: TestClient) -> None:
    # A code with surrounding whitespace should be trimmed and matched to the correct policy.
    b = make_bundle(code=" 72148 ")
    r = client.post("/v1/prior-auth", json=b)
    assert r.status_code == 201
    decision = r.json()
    assert decision["policy_id"] == "RAD-001"


def test_logs_are_redacted(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="priorauth")
    logging.getLogger("priorauth").info("lookup for member UHC123456789 born 1970-04-12")
    assert "UHC123456789" not in caplog.text and "1970-04-12" not in caplog.text


def test_coverage_period_invalid(client: TestClient) -> None:
    b = make_bundle(coverage_start="2026-01-01", coverage_end="2025-01-31")
    r = client.post("/v1/prior-auth", json=b)
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert "Coverage.period.end is before Coverage.period.start" in detail
    assert "2026-01-01" not in detail
    assert "2025-01-31" not in detail


def test_coverage_period_one_day_is_accepted(client: TestClient) -> None:
    b = make_bundle(coverage_start="2026-01-01", coverage_end="2026-01-01")
    r = client.post("/v1/prior-auth", json=b)
    assert r.status_code == 201


@pytest.mark.parametrize("status", ["cancelled", "draft", "entered-in-error"])
def test_non_active_claim_is_422(client: TestClient, status: str) -> None:
    r = client.post("/v1/prior-auth", json=make_bundle(claim_status=status))
    assert r.status_code == 422
    assert "Claim is not active" in r.json()["detail"]


def test_pended_listing_oldest_first(client: TestClient) -> None:
    # Submit a routine request first, then an urgent one. The urgent request has the
    # earlier review_due_by (72 hours vs 7 days), so it must come first — proving the
    # listing is sorted by review_due_by, not by insertion order.
    r1 = client.post("/v1/prior-auth", json=make_bundle(claim_id="pend-routine", therapy_weeks=1))
    assert r1.status_code == 201 and r1.json()["outcome"] == "pended"
    r2 = client.post("/v1/prior-auth", json=make_bundle(claim_id="pend-urgent", therapy_weeks=1, priority="stat"))
    assert r2.status_code == 201 and r2.json()["outcome"] == "pended"
    r = client.get("/v1/prior-auth", params={"outcome": "pended"})
    assert r.status_code == 200
    ids = [d["request_id"] for d in r.json()]
    assert ids == ["pend-urgent", "pend-routine"]


def test_unknown_outcome_is_422(client: TestClient) -> None:
    assert client.get("/v1/prior-auth", params={"outcome": "unknown"}).status_code == 422


def test_outcome_filter_returns_only_matching(client: TestClient) -> None:
    client.post("/v1/prior-auth", json=make_bundle())  # approved
    client.post("/v1/prior-auth", json=make_bundle(claim_id="pend-1", therapy_weeks=1))  # pended
    r = client.get("/v1/prior-auth", params={"outcome": "approved"})
    assert r.status_code == 200
    assert [d["request_id"] for d in r.json()] == ["req-001"]
    assert all(d["outcome"] == "approved" for d in r.json())
