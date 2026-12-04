from __future__ import annotations


def test_reject_non_active_claim(client, bundle):
    # Change the claim status to a non‑active value
    for entry in bundle["entry"]:
        resource = entry.get("resource", {})
        if resource.get("resourceType") == "Claim":
            resource["status"] = "cancelled"
            break

    response = client.post("/v1/prior-auth", json=bundle)
    assert response.status_code == 422
    # FastAPI returns the error message under the "detail" key
    assert "Claim is not active" in response.json().get("detail", "")
