from __future__ import annotations

import logging
from datetime import datetime

import pytest
from conftest import make_bundle
from fastapi.testclient import TestClient

from priorauth.models import Decision, Outcome, Reason


def test_submit_and_fetch(client: TestClient) -> None:
    r = client.post("/v1/prior-auth", json=make_bundle())
    assert r.status_code == 201
    assert r.json()["outcome"] == "approved"
    got = client.get("/v1/prior-auth/req-001")
    assert got.status_code == 200 and got.json()["auth_number"] == r.json()["auth_number"]


def test_unknown_request_is_404(client: TestClient) -> None:
    assert client.get("/v1/prior-auth/nope").status_code == 404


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


def _seed_pended(client: TestClient, request_id: str, review_due_by: datetime) -> None:
    from priorauth import api

    api.store.save(
        Decision(
            request_id=request_id,
            outcome=Outcome.PENDED,
            reasons=[Reason(code="CLINICAL_REVIEW", text="needs review")],
            decided_at=datetime(2026, 3, 1),
            review_due_by=review_due_by,
        )
    )


def test_pended_listing_oldest_first(client: TestClient) -> None:
    _seed_pended(client, "pend-late", datetime(2026, 3, 10))
    _seed_pended(client, "pend-early", datetime(2026, 3, 5))
    r = client.get("/v1/prior-auth", params={"outcome": "pended"})
    assert r.status_code == 200
    ids = [d["request_id"] for d in r.json()]
    assert ids == ["pend-early", "pend-late"]


def test_unknown_outcome_is_422(client: TestClient) -> None:
    assert client.get("/v1/prior-auth", params={"outcome": "unknown"}).status_code == 422


def test_outcome_filter_returns_only_matching(client: TestClient) -> None:
    client.post("/v1/prior-auth", json=make_bundle())  # approved
    _seed_pended(client, "pend-1", datetime(2026, 3, 5))
    r = client.get("/v1/prior-auth", params={"outcome": "approved"})
    assert r.status_code == 200
    assert [d["request_id"] for d in r.json()] == ["req-001"]
    assert all(d["outcome"] == "approved" for d in r.json())
