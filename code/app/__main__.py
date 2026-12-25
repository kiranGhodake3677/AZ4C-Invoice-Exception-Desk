"""CLI entry point. Run from this code/ directory with ``python -m app``."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from .config import CODE_DIR, MODEL_LOG, OUT_DIR, ensure_runtime_dirs, load_env_file
from .logging_utils import utc_now
from .workflow import pending_runs, resume_run, start_run

load_env_file()


def _read_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def score_case(result: dict[str, Any], expected: dict[str, Any]) -> float:
    """Score the assignment's five fields equally (0.0 to 1.0)."""
    checks = []
    checks.append(result.get("decision") == expected.get("decision"))
    accepted_reasons = expected.get("reason_code", [])
    if isinstance(accepted_reasons, str):
        accepted_reasons = [accepted_reasons]
    checks.append(result.get("reason_code") in accepted_reasons)
    expected_amount = expected.get("amount")
    if isinstance(expected_amount, dict):
        target = float(expected_amount.get("value", 0))
        tolerance = float(expected_amount.get("tolerance", 0))
        actual = result.get("amount")
        checks.append(actual is not None and abs(float(actual) - target) <= tolerance)
    elif expected_amount is None:
        checks.append(result.get("amount") is None)
    else:
        checks.append(result.get("amount") is not None and abs(float(result["amount"]) - float(expected_amount)) <= 0.01)
    checks.append(set(expected.get("must_cite", [])).issubset(set(result.get("citations", []))))
    checks.append(result.get("needs_human") is expected.get("needs_human"))
    return sum(checks) / len(checks)


def cmd_run(args: argparse.Namespace) -> None:
    case = _read_json(args.case)
    result = start_run(case, auto_approve=args.auto_approve, output_path=args.out)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if result.get("status") == "pending_approval":
        print(
            f"\nPaused for AP approval. Resume after restart with:\n"
            f"python -m app approve {result['run_id']} --action approve"
        )


def _expected_folder(cases_dir: Path) -> Path:
    if (cases_dir / "expected").is_dir():
        return cases_dir / "expected"
    if (cases_dir.parent / "expected").is_dir():
        return cases_dir.parent / "expected"
    raise FileNotFoundError(f"Could not find expected/ beside {cases_dir}")


def cmd_eval(args: argparse.Namespace) -> None:
    cases_dir = Path(args.cases).resolve()
    expected_dir = _expected_folder(cases_dir)
    ensure_runtime_dirs()
    per_case = []
    case_files = sorted(cases_dir.glob("*.json"))
    for case_file in case_files:
        expected_file = expected_dir / case_file.name
        if not expected_file.is_file():
            print(f"{case_file.name}: missing expected answer: {expected_file}", file=sys.stderr)
            per_case.append({"case_id": case_file.stem, "score": 0.0})
            continue
        case = _read_json(case_file)
        expected = _read_json(expected_file)
        try:
            result = start_run(case, auto_approve=True, output_path=str(OUT_DIR / case_file.name), dry_run=True)
            score = score_case(result, expected)
            print(f"{case['case_id']}  {score:.2f}  {result.get('decision')} / {result.get('reason_code')}")
        except Exception as exc:
            print(f"{case.get('case_id', case_file.stem)}: {type(exc).__name__}: {exc}", file=sys.stderr)
            score = 0.0
        per_case.append({"case_id": case.get("case_id", case_file.stem), "score": round(score, 4)})

    total = round(100 * sum(item["score"] for item in per_case) / len(per_case), 1) if per_case else 0.0
    print(f"Score: {total}% over {len(per_case)} cases")
    if cases_dir.is_relative_to(CODE_DIR / "tests"):
        report = {"cases": len(per_case), "score": total, "per_case": per_case, "generated_at": utc_now()}
        (CODE_DIR / "tests" / "score.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


def cmd_approve(args: argparse.Namespace) -> None:
    result = resume_run(
        args.run_id,
        args.action,
        new_decision=args.new_decision,
        note=args.note,
        approver=args.approver,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))


def cmd_pending(_: argparse.Namespace) -> None:
    rows = pending_runs()
    if not rows:
        print("No runs are waiting for AP approval.")
        return
    for row in rows:
        suggestion = row.get("suggestion") or {}
        print(
            f"{row['run_id']} | {row['invoice_id']} | {suggestion.get('decision')} | "
            f"{suggestion.get('reason_code')} | ₹{suggestion.get('amount')}"
        )


def _read_model_events(trace_id: str) -> list[dict[str, Any]]:
    if not MODEL_LOG.is_file():
        return []
    rows = []
    for line in MODEL_LOG.read_text(encoding="utf-8").splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("trace_id") == trace_id:
            rows.append(event)
    return rows


def cmd_compare(args: argparse.Namespace) -> None:
    cases_dir = Path(args.cases).resolve()
    expected_dir = _expected_folder(cases_dir)
    case_files = sorted(cases_dir.glob("*.json"))[: args.limit or None]
    providers = [name.strip().lower() for name in args.models.split(",") if name.strip()]
    for provider in providers:
        if provider not in {"groq", "gemini"}:
            raise ValueError("--models accepts groq,gemini only")
        key_name = "GROQ_API_KEY" if provider == "groq" else "GEMINI_API_KEY"
        if not os.environ.get(key_name):
            raise RuntimeError(f"Set {key_name} in .env before comparing {provider}.")
    if len(providers) < 2:
        raise ValueError("Provide both providers for a comparison, for example --models groq,gemini")

    report: dict[str, Any] = {
        "generated_at": utc_now(),
        "cases": len(case_files),
        "pricing_assumption": "Standard paid list rates; estimate only, checked 23 Dec 2026.",
        "providers": {},
    }
    for provider in providers:
        per_case = []
        total_score = 0.0
        total_cost = 0.0
        total_latency = 0.0
        total_input = 0
        total_output = 0
        successful_calls = 0
        fallback_events = 0
        for case_file in case_files:
            case = _read_json(case_file)
            expected = _read_json(expected_dir / case_file.name)
            result = start_run(
                case, auto_approve=True, dry_run=True, provider_override=provider,
                output_path=None,
            )
            score = score_case(result, expected)
            events = _read_model_events(result.get("trace_id", ""))
            actual_calls = [event for event in events if event.get("provider")]
            fallback_events += sum(event.get("status") == "fallback_no_model_call" for event in events)
            successful_calls += sum(event.get("status") == "success" for event in actual_calls)
            total_cost += sum(float(event.get("estimated_cost_usd", 0)) for event in actual_calls)
            total_latency += sum(float(event.get("latency_ms", 0)) for event in actual_calls)
            total_input += sum(int(event.get("input_tokens", 0)) for event in actual_calls)
            total_output += sum(int(event.get("output_tokens", 0)) for event in actual_calls)
            total_score += score
            per_case.append({
                "case_id": case.get("case_id"),
                "score": round(score, 4),
                "decision": result.get("decision"),
                "reason_code": result.get("reason_code"),
                "model_calls": len(actual_calls),
                "estimated_cost_usd": round(sum(float(event.get("estimated_cost_usd", 0)) for event in actual_calls), 8),
            })
        count = len(case_files) or 1
        report["providers"][provider] = {
            "mean_score_percent": round(100 * total_score / count, 1),
            "cases": len(case_files),
            "successful_model_calls": successful_calls,
            "fallback_events": fallback_events,
            "input_tokens": total_input,
            "output_tokens": total_output,
            "estimated_total_cost_usd": round(total_cost, 8),
            "estimated_cost_per_case_usd": round(total_cost / count, 8),
            "total_model_latency_ms": round(total_latency, 2),
            "average_model_latency_ms_per_case": round(total_latency / count, 2),
            "per_case": per_case,
        }

    ensure_runtime_dirs()
    output = OUT_DIR / "model_comparison.json"
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"\nSaved comparison to {output}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app", description="LangGraph UC1: Invoice exception desk")
    sub = parser.add_subparsers(dest="command", required=True)

    run_parser = sub.add_parser("run", help="run one case end to end")
    run_parser.add_argument("--case", required=True)
    run_parser.add_argument("--out", required=True)
    run_parser.add_argument("--auto-approve", action="store_true")
    run_parser.set_defaults(func=cmd_run)

    eval_parser = sub.add_parser("eval", help="run a folder of cases against expected answers")
    eval_parser.add_argument("--cases", required=True)
    eval_parser.set_defaults(func=cmd_eval)

    approval_parser = sub.add_parser("approve", help="resume a paused approval")
    approval_parser.add_argument("run_id")
    approval_parser.add_argument("--action", required=True, choices=["approve", "reject", "change"])
    approval_parser.add_argument("--new-decision", choices=["pay", "hold", "escalate"])
    approval_parser.add_argument("--note", default="")
    approval_parser.add_argument("--approver", default="AP manager")
    approval_parser.set_defaults(func=cmd_approve)

    pending_parser = sub.add_parser("pending", help="list runs waiting for AP approval")
    pending_parser.set_defaults(func=cmd_pending)

    compare_parser = sub.add_parser("compare", help="run the same cases on Groq and Gemini and compare score/cost/time")
    compare_parser.add_argument("--cases", required=True)
    compare_parser.add_argument("--models", default="groq,gemini")
    compare_parser.add_argument("--limit", type=int, default=0)
    compare_parser.set_defaults(func=cmd_compare)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
