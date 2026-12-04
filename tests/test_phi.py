from __future__ import annotations

from priorauth.phi import redact, redact_obj


def test_redacts_common_identifiers() -> None:
    text = "SSN 123-45-6789, call (555) 201-3344 or ana.rivera@example.com, member UHC123456789, DOB 1970-04-12"
    out = redact(text)
    for leaked in ("123-45-6789", "201-3344", "ana.rivera@example.com", "UHC123456789", "1970-04-12"):
        assert leaked not in out
    assert "[SSN]" in out and "[EMAIL]" in out and "[MEMBER_ID]" in out


def test_leaves_clinical_codes_alone() -> None:
    assert redact("CPT 72148 for M5450") == "CPT 72148 for M5450"


def test_redact_obj_masks_phi_keys() -> None:
    out = redact_obj({"name": [{"family": "Rivera"}], "birthDate": "1970-04-12", "code": "72148"})
    assert out == {"name": "[REDACTED]", "birthDate": "[REDACTED]", "code": "72148"}


def test_redacts_npis_with_their_own_label() -> None:
    out = redact("referring NPI 1245319599, rendering NPI 1234567893")
    assert "1245319599" not in out and "1234567893" not in out
    assert out == "referring NPI [NPI], rendering NPI [NPI]"


def test_npi_check_digit_separates_npis_from_other_numbers() -> None:
    assert "[NPI]" not in redact("1234567890")  # fails the NPI check digit: masked as a phone number instead
    assert redact("call 555-201-3344") == "call [PHONE]"


def test_redact_obj_masks_npi_key() -> None:
    assert redact_obj({"npi": "1245319599", "code": "72148"}) == {"npi": "[REDACTED]", "code": "72148"}
