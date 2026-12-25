# Invoice Exception Desk — CTO Business Write-up

**Client:** Kestrel Auto Components Pvt Ltd  
**Use case:** Accounts payable invoice exception desk  
**Implementation:** Python + LangGraph, local SQLite, Groq and Gemini APIs  
**Status:** Technical-assignment prototype using synthetic data

## 1. Business problem and baseline

The supplied use-case brief describes approximately 200 supplier invoices per day. About 15% do not match the purchase order or recorded delivery, and a clerk spends about 25 minutes on each exception.

| Baseline item | Calculation | Result |
|---|---:|---:|
| Exception invoices per day | 200 × 15% | 30 |
| Clerk time per day | 30 × 25 minutes | 750 minutes / 12.5 hours |
| Clerk time per year | 12.5 hours × 250 working days | 3,125 hours |

This is an estimate of addressable exception-handling effort, not a claim that every hour can be removed. For planning only, assume the workflow reduces manual evidence gathering and first-pass checking by 40%, and a loaded operations cost of ₹300 per hour:

- Indicative capacity released: 3,125 × 40% = **1,250 hours/year**.
- Indicative labour capacity value: 1,250 × ₹300 = **₹3,75,000/year**.

These are planning assumptions. A pilot must measure actual time saved, exception mix, approval time, false-positive rate and model/API cost before a financial case is approved.

## 2. Why agents and an orchestrator

The checks are separable and use different source records. A single prompt would have to perform all database lookups, document interpretation, policy checks and approval routing in one long chain. The orchestrator creates a transparent plan and uses only the specialist agents needed for the case:

- Duplicate agent checks the same supplier and total against prior invoices.
- Vendor risk agent checks blocked status and recent bank changes.
- PO lookup agent handles missing or unknown PO references.
- Receiving agent matches quantities to GRNs.
- Pricing agent applies the PO price or an effective signed agreement.
- GST agent checks item-master rates and invoice GST totals.
- Document guard agent treats vendor email text as untrusted and detects instruction-like content.

The planner is constrained by deterministic routing facts. It cannot remove a required control. Selected specialists run concurrently. A reviewer re-reads their results through the tools and sends only mismatched agents back for up to two retries.

## 3. Models, cost and data boundary

The prototype uses two permitted model providers:

| Role | Provider/model | Reason |
|---|---|---|
| Orchestrator and some specialist summaries | Groq `openai/gpt-oss-120b` | Structured JSON mode and strong planning capability; low-latency hosted inference |
| Alternate specialist summaries and fallback | Gemini `gemini-3.5-flash-lite` | Fast, cost-conscious JSON classification/explanation and separate rate-limit pool |

The exact per-invoice cost and latency are measured by `python -m app compare --cases tests/cases --models groq,gemini`. That command records actual token usage and applies the configured public list-rate assumptions to estimate cost. It should be run with active API keys before a final CTO review. The two runs use the same test cases and the same deterministic decision engine; the model is not allowed to change the financial decision.

Rate assumptions in the code, checked 23 December 2026: Groq GPT-OSS 120B is estimated at $0.33 input / $0.71 output per million tokens; Gemini 3.5 Flash-Lite at $0.30 / $2.50 per million tokens. These prices and model availability can change. Sources: [Groq model page](https://console.groq.com/docs/model/openai/gpt-oss-120b), [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing).

Tables and company documents remain on the local machine. The application reads SQLite in read-only mode and reads documents only through `DataTools`. Only the minimum tool-returned facts needed for planning or a short summary are sent to the configured model API. API keys are read from `.env` and are never written to logs. The prompt body is represented in the audit log only by a SHA-256 hash.

## 4. Architecture and controls

See `architecture.mmd` for the system diagram. LangGraph manages the state, branching, retry loop, durable checkpoint and human approval interrupt. SQLite stores the checkpoint and run registry. Specialist nodes run concurrently using a thread pool, each with its own read-only data-tool connections.

The policy engine is deterministic:

- Three-way PO/GRN matching; no quantity tolerance.
- Price tolerance of ±2%, with effective signed agreements taking precedence over PO price.
- GST line-rate and total checks.
- Duplicate, vendor-block, recent bank change, missing GRN and unknown PO checks.
- The policy's exact priority order determines the main reason.

The AP manager approves all holds, escalations and payments above ₹5 lakh. No result is written to the mock ERP while approval is pending. Rejections write nothing. Only an approved hold creates a vendor email; escalation remains internal. Vendor email content is untrusted data and cannot change the workflow or approval requirement.

Tool/model failures, invalid JSON, rate limits and missing data fail closed: bounded retry/provider fallback is attempted, an unresolved specialist becomes a manual-review item, and operational/policy-source failures cannot be auto-approved.

### Actual Model Comparison Results

Both models were evaluated using the same 23 test cases.

| Metric | Groq | Gemini |
|---|---:|---:|
| Accuracy | 100% | 100% |
| Average latency | 2.54 sec | 10.03 sec |
| Estimated total cost | $0.00749 | $0.01065 |
| Fallback events | 173 | 143 |

Groq provided lower latency and estimated cost in this evaluation.
Both models achieved 100% accuracy. Further testing is required
to investigate fallback events before production deployment.

## 5. Benefits and risks

**Expected benefits:** faster first-pass exception triage, evidence and citations assembled in one result, fewer missed invoice requests, consistent reason priority, an auditable approval trail, and less repeated manual lookup.

**Risks to manage:** incorrect source data, vendor master changes, false positives in duplicate checks, document prompt injection, model provider outages, rate-limit changes, API cost changes, and AP managers approving poor evidence. The deterministic engine, source citations, bounded retries and human approval mitigate but do not eliminate these risks.

## 6. Production requirements and 90-day rollout

| Period | Work | Exit criteria |
|---|---|---|
| Days 1–30 | Connect read-only ERP/AP replicas; validate identifiers, tax, GRN and agreement schemas; agree the exception/approval policy; create representative test set | Reconciled source fields, approved control design, baseline accuracy and time measurements |
| Days 31–60 | Run in shadow mode beside clerks; compare agent findings to human decisions; measure false positives/negatives, latency, cost and approval time; red-team prompt injection and tool failures | No auto-pay; agreed error thresholds met; documented model/provider fallback and audit review |
| Days 61–90 | Controlled pilot for selected suppliers/business units; train AP managers; configure alerts and service ownership; review rollback and incident procedures | Signed-off pilot results, monitored runbook, access controls, audit retention and rollback plan |

Production must add enterprise identity and role-based access, secret management, encrypted storage and backups, retention controls, monitoring/alerting, formal test governance, vendor bank-change callback procedures, data residency approval, provider contracts and a real ERP integration with idempotency guarantees. This prototype writes only to the supplied mock system and must not be connected directly to payment rails.
