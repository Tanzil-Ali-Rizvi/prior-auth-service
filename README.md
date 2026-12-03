# prior-auth-service

[![CI](https://github.com/Tanzil-Ali-Rizvi/prior-auth-service/actions/workflows/ci.yml/badge.svg)](https://github.com/Tanzil-Ali-Rizvi/prior-auth-service/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%20|%203.12%20|%203.13-blue)
![License](https://img.shields.io/badge/license-MIT-green)

**A prior-authorization API for a health plan**: a provider submits a FHIR R4 request (the Da Vinci PAS shape:
Patient + Coverage + Claim with `use = preauthorization`), and rules decide whether the service is approved, pended
for a clinician, denied for an administrative reason, or needs no authorization.

This repository is also the codebase that [**sdlc-agent**](https://github.com/Tanzil-Ali-Rizvi/sdlc-agent) maintains:
issues labelled `agent:ready` are turned into pull requests by the agent and reviewed by a human. See
[how the agent works on this repository](#maintained-by-an-agent).

## What it does

- **Intake:** parses the FHIR bundle, keeps only what the rules need (no names, addresses or contact details), and
  rejects unusable bundles with a 422 that names the field but never echoes PHI.
- **Rules** ([`policies.yaml`](src/priorauth/policies.yaml)): service codes that need authorization, diagnosis
  criteria (ICD-10-CM, with prefix wildcards), conservative-therapy and imaging requirements, age limits, quantity
  limits, and red-flag diagnoses that waive the criteria. The policies are illustrative, not any real plan's.
- **Decisions:** the engine approves or pends; it never makes a clinical denial (only a clinician may). Pended
  requests carry the review deadline from CMS-0057-F: 72 hours for expedited requests, 7 calendar days otherwise.
- **PHI safety:** a logging filter redacts member ids, SSNs, phone numbers, emails and dates from every log line;
  the audit trail records decisions without PHI.

```
POST /v1/prior-auth        FHIR Bundle in, decision out
GET  /v1/prior-auth/{id}   a stored decision
GET  /v1/policies          policies that require prior authorization
GET  /v1/audit             audit trail (no PHI)
GET  /health
```

## Run it

```bash
pip install -e ".[dev]"
uvicorn priorauth.api:app --reload
curl -s localhost:8000/v1/prior-auth -H 'content-type: application/json' -d @examples/mri-lumbar-request.json
```

`pytest`, `ruff check .` and `mypy` (strict) run in CI on Python 3.11 to 3.13.

## Maintained by an agent

[`.agent.yml`](.agent.yml) is the contract with the agent: how to set up and check the code, which paths it may
never change (CI, the PHI redaction module), which need specialist review (medical policy criteria get the
`needs-clinical-review` label), and a size limit. To hand an issue to the agent, label it `agent:ready`. It replies
with a pull request, a question, or a reason it is handing the issue back. Comment `/agent revise <what to change>`
on its pull request to get a revision. It never merges.
