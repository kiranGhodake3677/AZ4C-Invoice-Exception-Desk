# Kestrel AP Invoice Exception Desk — LangGraph

An end-to-end, local-first AI-agent workflow for checking supplier invoices against purchase orders, goods receipts, item tax rates, signed vendor price agreements and the AP policy. The project is implemented inside the starter repository's `code/` folder; files outside `code/` are kept unchanged.

## 1. What it does

Input is one case JSON containing an invoice ID. The LangGraph workflow:

1. Reads the invoice and relevant metadata through read-only `DataTools`.
2. Builds a case-specific plan with the orchestrator.
3. Runs the selected specialist agents concurrently.
4. Independently checks their reason codes and evidence against fresh tool reads.
5. Sends incorrect or failed specialist work back for at most two retries.
6. Applies the AP policy in code and creates a `pay`, `hold` or `escalate` decision.
7. Pauses for the AP manager when the policy requires approval.
8. Saves approved decisions to the mock ERP JSONL file and writes a vendor email only for an approved hold.

A model never chooses the financial result. Deterministic checks against source records and the AP policy decide the result. LLMs are used for constrained planning and short explanations only.

## 2. Project layout

```text
code/
  app/
    __main__.py       CLI: run, eval, approve, pending, compare
    workflow.py       LangGraph nodes, routing, retries, parallel fan-out, approval
    agents.py         Simple specialist agents and their evidence checks
    tools.py          Read-only SQLite and document tools
    decision.py       Priority order and deterministic decision rules
    models.py         Groq/Gemini routing, retry and model-call logging
    store.py          SQLite run registry and approved mock ERP writes
    approval_ui.py    Optional Streamlit AP manager screen
  tests/
    cases/            23 additional case inputs
    expected/         Expected answers for all 23 cases
  docs/
    architecture.mmd
    cto_business_writeup.md
  requirements.txt
  .env.example
  AI_USAGE.md
```

The source `data/`, `docs/`, `samples/`, `schema/` and assignment files at repository root are read-only inputs. The database is opened with SQLite `mode=ro`.

## 3. Setup (Python 3.12)

Run the starter's activity-recording setup from the repository root before using an AI coding assistant, as instructed in `START_HERE.md`. Keep `.az4c/`, `.claude/`, `.cursor/` and `.github/` tracking files exactly as provided. Do not put private information in AI prompts.

From the `code/` folder:

### Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

### macOS / Linux / Git Bash

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
```

Open `.env` and add one or both model API keys. Use only these supplied key/base-URL variables:

- `GROQ_API_KEY` and `GROQ_BASE_URL`
- `GEMINI_API_KEY` and `GEMINI_BASE_URL`

The default model IDs are `openai/gpt-oss-120b` on Groq and `gemini-3.5-flash-lite` on Gemini. Both are configurable with `GROQ_MODEL` and `GEMINI_MODEL` if the provider changes its catalogue. `LLM_MODE=auto` uses configured keys and automatically falls back to deterministic tool-based summaries when a key is absent or a model call fails. Set `LLM_MODE=off` to run without any LLM calls.

Never commit `.env` or API keys. The `code/.gitignore` excludes `.env`, runtime state and logs.

## 4. Run one invoice end to end

Run commands from `code/`:

```bash
python -m app run --case ../samples/UC1-S01.json --out out/UC1-S01.json
```

A clean invoice below ₹5 lakh is saved automatically. A hold, escalation or payment above ₹5 lakh pauses for approval and prints a `run_id`. The decision is not written to the mock ERP while approval is pending.

List pending approvals:

```bash
python -m app pending
```

Approve, reject or change and approve after the process has restarted:

```bash
python -m app approve RUN-XXXXXXXXXXXX --action approve --note "Evidence reviewed"
python -m app approve RUN-XXXXXXXXXXXX --action reject --note "Need vendor callback"
python -m app approve RUN-XXXXXXXXXXXX --action change --new-decision hold --note "Request corrected invoice"
```

The SQLite checkpointer persists a paused LangGraph run under the same `run_id`. Resuming uses that checkpoint. Rejections do not write to the mock ERP or vendor outbox. Approved holds create `mock_system/outbox/<invoice_id>.md`; escalations are kept internal.

For evaluation only, the `--auto-approve` option bypasses the human gate:

```bash
python -m app run --case ../samples/UC1-S01.json --out out/demo.json --auto-approve
```

A model/tool/source/policy error is never silently auto-approved, even when the flag is supplied.

## 5. Evaluate test cases

Run the five public cases:

```bash
python -m app eval --cases ../samples
```

Run the 23 additional cases included in this project:

```bash
python -m app eval --cases tests/cases
```

The evaluator compares the decision, reason code, amount (with the expected tolerance), required citations and `needs_human` flag. It prints the score and writes `tests/score.json`. The checked-in expected answers are synthetic test expectations from the supplied data pack; regenerate the score by running the command in your own Python environment after installing requirements.

The test set covers all policy categories, priority when multiple reasons apply, both sides of the ₹5 lakh approval threshold, both duplicate invoices, missing GRNs, unknown POs, signed and unsigned pricing rules, and a vendor email containing an instruction-like prompt injection. It includes the five supplied public cases plus 23 additional hard cases.

Run the offline business-rule checks (no API key or LangGraph package is needed for this deterministic test layer):

```bash
LLM_MODE=off python -m unittest discover -s tests -v
```

## 6. Compare Groq and Gemini

With both API keys set, run the same test suite once per model:

```bash
python -m app compare --cases tests/cases --models groq,gemini
```

Use `--limit 5` for a quick comparison. The command saves `out/model_comparison.json` with the policy score, model calls, input/output tokens, estimated USD cost, and model-call latency. The decision engine remains the same in both runs, so the comparison measures model-assisted planning and explanation around a fixed policy engine, not different financial rule implementations.

Cost figures are estimates from usage tokens and the rate assumptions in `app/config.py`. Current reference rates used by this build (checked 23 Dec 2026) are Groq GPT-OSS 120B: $0.33 input / $0.71 output per 1M tokens; Gemini 3.5 Flash-Lite: $0.30 input / $2.50 output per 1M tokens. Provider prices and model access can change; use the providers' live pricing before presenting a commercial estimate. Sources: [Groq model pricing](https://console.groq.com/docs/model/openai/gpt-oss-120b) and [Google Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing).

## 7. Optional approval screen

```bash
streamlit run app/approval_ui.py
```

The screen starts an invoice review, shows evidence and specialist findings, lists pending runs, and allows an AP manager to approve, reject or change the decision. It uses the same LangGraph workflow and persisted checkpoint as the CLI.

## 8. Logs and saved data

- `out/model_calls.jsonl`: one key-free record per model call or fallback, including provider, model, attempt, latency, token counts, estimated cost, status and prompt hash.
- `out/run_trace.jsonl`: workflow node and retry events.
- `out/model_comparison.json`: model comparison report.
- `state/langgraph_checkpoints.sqlite`: LangGraph durable state.
- `state/run_registry.sqlite`: run IDs and approval status.
- `mock_system/erp_payment_status.jsonl`: approved decision records.
- `mock_system/outbox/`: vendor emails for approved holds only.

The starter activity recorder remains unchanged. Model logs do not store API keys or full prompts.

## 9. Requirements mapping

| Assignment requirement | Implementation |
|---|---|
| Orchestrator and at least 3 specialists | LangGraph orchestrator; Duplicate, Receiving, Pricing, Tax, PO Lookup, Vendor Risk and Document Guard agents |
| Different inputs select different teams | PO found/missing, vendor risk indicators and email availability change the specialist plan |
| Agent data only through tools | All SQL and document access is encapsulated in `DataTools`; agents have no direct file/database reads |
| Check agent answers and retry | Independent reviewer compares codes/citations against a fresh tool read; at most 2 retries |
| Log every model call | `ModelRouter` writes every success/failure attempt and no-key fallback to JSONL |
| Save a decision | Approved result is written to the mock ERP; the run result is written to the requested output path |
| Human approval before saving | LangGraph `interrupt()` and Streamlit/CLI resume gate for holds, escalations and large payments |
| Skip unneeded agents | Conditional planner does not run PO/receiving/pricing when PO is missing; risk/document agents only when relevant |
| Send disagreeing work back | Review node retries only mismatched specialist agents, capped at 2 rounds |
| Bad answers, tool failures, missing data, rate limits | JSON validation, provider fallback, bounded retry, failed-tool escalation and fail-closed approval gate |
| Parallel independent specialists | `ThreadPoolExecutor` launches selected specialists concurrently from one graph node |
| Paused run survives restart | `SqliteSaver` LangGraph checkpoint plus stable `run_id` thread ID |
| Untrusted documents | Vendor email is explicitly untrusted; signed agreements are parsed only as structured rows; email instructions never alter policy checks |
| 20+ hard tests and score | 23 cases and expected answers in `tests/`; eval writes `tests/score.json` |
| Compare two models on same tests | `python -m app compare --models groq,gemini` reports score, time and estimated cost |
| Business write-up for CTO | `docs/cto_business_writeup.md` |
| Architecture diagram | `docs/architecture.mmd` |
| Bonus approval screen | `app/approval_ui.py` (Streamlit) |

## 10. Design limits and submission checks

This is a local synthetic-data demonstration, not a live payment integration. It does not call a bank, send a real vendor email or write to a production ERP. A human approval is still required by the AP policy. The model does not set prices, quantities, tax rates or final decisions.

Before submitting, run both eval commands, run the comparison with valid keys, try one hold and one escalation through the approval UI, inspect the saved JSONL record and outbox email, and review every file so you can explain it in the technical interview. Add your own run results to `tests/score.json` and your actual coding-assistant usage to `AI_USAGE.md`.
