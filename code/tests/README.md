# Test coverage

The project has two layers of deterministic tests:

- The five public assignment cases are under `../samples/` with official expected answers under `../samples/expected/`.
- The 23 additional hard cases are under `cases/` with matching expected answers under `expected/`.

Run the complete rule-level test suite without model keys:

```bash
LLM_MODE=off python -m unittest discover -s tests -v
```

Run the full LangGraph acceptance/evaluation path after installing `requirements.txt`:

```bash
python -m app eval --cases ../samples
python -m app eval --cases tests/cases
```

The LangGraph evaluator writes `tests/score.json` after the 23-case run. Do not hand-edit that score; regenerate it from the run output.

## Additional case inventory

| Case | Main scenario | Expected primary reason |
|---|---|---|
| UC1-T01 | Clean invoice below approval threshold | CLEAN_MATCH |
| UC1-T02 | Clean invoice above ₹5 lakh approval threshold | CLEAN_MATCH |
| UC1-T03 | Invoice quantity exceeds received quantity | QTY_SHORT |
| UC1-T04 | Quantity shortfall and GST mismatch together | QTY_SHORT |
| UC1-T05 | Price outside the permitted tolerance | PRICE_VARIANCE |
| UC1-T06 | Invoice GST does not match item master | GST_MISMATCH |
| UC1-T07 | Purchase order has no goods receipt | MISSING_GRN |
| UC1-T08 | Duplicate invoice with matching vendor/amount/date | DUPLICATE |
| UC1-T09 | Reverse duplicate pair | DUPLICATE |
| UC1-T10 | Vendor is blocked | VENDOR_BLOCKED |
| UC1-T11 | Blocked vendor and price variance | VENDOR_BLOCKED |
| UC1-T12 | Recent bank change and high invoice value | BANK_CHANGE_RISK |
| UC1-T13 | Bank-change risk and price variance | BANK_CHANGE_RISK |
| UC1-T14 | Referenced purchase order is unknown | UNKNOWN_PO |
| UC1-T15 | Price exception plus instruction-like vendor email | PRICE_VARIANCE |
| UC1-T16 | Low-value quantity shortfall | QTY_SHORT |
| UC1-T17 | Separate GST mismatch example | GST_MISMATCH |
| UC1-T18 | Missing GRN on a high-value invoice | MISSING_GRN |
| UC1-T19 | Additional quantity shortfall | QTY_SHORT |
| UC1-T20 | Additional price variance | PRICE_VARIANCE |
| UC1-T21 | Additional bank-change risk | BANK_CHANGE_RISK |
| UC1-T22 | Blocked vendor and missing GRN | VENDOR_BLOCKED |
| UC1-T23 | Blocked vendor and GST mismatch | VENDOR_BLOCKED |

The suite checks decision, primary reason, amount tolerance, required citations and human-approval flag. It also has focused tests for changing specialist teams, signed agreement parsing, prompt-injection handling, reason priority, read-only database access, fail-closed missing data and the two-retry limit.
