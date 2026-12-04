"""PHI redaction for anything written to logs.

HIPAA's Safe Harbor method lists 18 identifiers. The ones that can realistically reach a log line in this service
are covered here: member ids, SSNs, phone numbers, email addresses, dates and names passed as structured fields.
Provider NPIs are not PHI, but the logging policy treats them as sensitive identifiers, so they are masked too.
A logging filter applies it to every record, so a developer who logs a request by mistake does not leak it.
"""

from __future__ import annotations

import logging
import re
from typing import Any

NPI = re.compile(r"(?<!\d)[12]\d{9}(?!\d)")


def is_npi(number: str) -> bool:
    """A valid NPI: 10 digits whose last is the Luhn check digit of the 9 before it, prefixed with 80840 (the
    health-industry issuer code, as CMS specifies)."""
    digits = [int(d) for d in "80840" + number]
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 1:
            d *= 2
            d = d - 9 if d > 9 else d
        total += d
    return len(number) == 10 and total % 10 == 0


def redact_npis(text: str) -> str:
    """Runs before the phone pattern, which would otherwise mask a bare NPI as [PHONE]."""
    return NPI.sub(lambda m: "[NPI]" if is_npi(m.group()) else m.group(), text)


PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("PHONE", re.compile(r"(?<!\d)(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?!\d)")),
    ("MEMBER_ID", re.compile(r"\b[A-Z]{1,3}\d{6,12}\b")),
    ("DATE", re.compile(r"\b(?:19|20)\d{2}-\d{2}-\d{2}\b")),
]

PHI_KEYS = {"member_id", "birth_date", "birthDate", "name", "given", "family", "address", "telecom", "ssn",
            "subscriberId", "phone", "email", "npi"}  # fmt: skip


def redact(text: str) -> str:
    text = redact_npis(text)
    for label, pattern in PATTERNS:
        text = pattern.sub(f"[{label}]", text)
    return text


def redact_obj(obj: Any) -> Any:
    """Redact a JSON-like object: PHI keys are masked whole, every string is pattern-redacted."""
    if isinstance(obj, dict):
        return {k: "[REDACTED]" if k in PHI_KEYS else redact_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_obj(v) for v in obj]
    if isinstance(obj, str):
        return redact(obj)
    return obj


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        return True


def install(logger: logging.Logger | None = None) -> None:
    target = logger or logging.getLogger("priorauth")
    if not any(isinstance(f, RedactingFilter) for f in target.filters):
        target.addFilter(RedactingFilter())
