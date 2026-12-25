"""Durable run registry and idempotent mock ERP writes."""
from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import MOCK_SYSTEM_DIR, REGISTRY_DB, ensure_runtime_dirs
from .decision import write_vendor_hold_email
from .logging_utils import append_jsonl, utc_now
from .tools import DataTools


def _connect() -> sqlite3.Connection:
    ensure_runtime_dirs()
    connection = sqlite3.connect(REGISTRY_DB)
    connection.row_factory = sqlite3.Row
    connection.execute("""
        CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY,
            case_id TEXT NOT NULL,
            invoice_id TEXT NOT NULL,
            status TEXT NOT NULL,
            suggestion_json TEXT,
            result_json TEXT,
            output_path TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    connection.commit()
    return connection


def register_run(run_id: str, case_id: str, invoice_id: str, output_path: str | None = None) -> None:
    now = utc_now()
    with closing(_connect()) as connection:
        connection.execute(
            "INSERT INTO runs(run_id,case_id,invoice_id,status,output_path,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            (run_id, case_id, invoice_id, "running", output_path, now, now),
        )
        connection.commit()


def update_run(run_id: str, status: str, suggestion: dict[str, Any] | None = None, result: dict[str, Any] | None = None) -> None:
    now = utc_now()
    with closing(_connect()) as connection:
        connection.execute(
            "UPDATE runs SET status=?, suggestion_json=?, result_json=?, updated_at=? WHERE run_id=?",
            (
                status,
                json.dumps(suggestion, ensure_ascii=False) if suggestion is not None else None,
                json.dumps(result, ensure_ascii=False) if result is not None else None,
                now,
                run_id,
            ),
        )
        connection.commit()


def get_run(run_id: str) -> dict[str, Any] | None:
    with closing(_connect()) as connection:
        row = connection.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
    return dict(row) if row else None


def list_pending_runs() -> list[dict[str, Any]]:
    with closing(_connect()) as connection:
        rows = connection.execute(
            "SELECT * FROM runs WHERE status='pending_approval' ORDER BY created_at"
        ).fetchall()
    output = []
    for row in rows:
        record = dict(row)
        record["suggestion"] = json.loads(record.pop("suggestion_json") or "{}")
        record.pop("result_json", None)
        output.append(record)
    return output


def write_output(path_value: str | None, result: dict[str, Any]) -> None:
    if not path_value:
        return
    path = Path(path_value).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def persist_approved_result(state: dict[str, Any]) -> dict[str, Any]:
    """Apply the approval outcome, then write exactly once to mock_system/."""
    result = dict(state["result"])
    approval = state.get("approval") or {"action": "not_required"}
    action = approval.get("action", "not_required")
    dry_run = bool(state.get("dry_run"))

    if action == "reject":
        result["approval"] = {"action": "rejected", "approver": approval.get("approver", "AP manager")}
        result["status"] = "rejected_no_mock_write"
        result["mock_system_written"] = False
        write_output(state.get("output_path"), result)
        return result

    if action == "change":
        new_decision = approval.get("new_decision")
        if new_decision not in {"pay", "hold", "escalate"}:
            raise ValueError("A changed decision must be pay, hold or escalate")
        result["human_override"] = {
            "original_decision": result["decision"],
            "new_decision": new_decision,
            "note": approval.get("note", ""),
        }
        result["decision"] = new_decision
        result["needs_human"] = True

    result["approval"] = {
        "action": "approved" if action in {"approve", "not_required"} else "changed_and_approved",
        "approver": approval.get("approver", "AP manager"),
        "approved_at": utc_now(),
        "note": approval.get("note", ""),
    }
    result["status"] = "dry_run_complete" if dry_run else "approved_and_saved"
    result["mock_system_written"] = not dry_run

    if not dry_run:
        invoice_id = state["invoice_id"]
        tools = DataTools(state.get("data_dir"))
        invoice = tools.invoice(invoice_id)
        if invoice is None:
            raise ValueError(f"Cannot save: source invoice {invoice_id} no longer exists")
        MOCK_SYSTEM_DIR.mkdir(parents=True, exist_ok=True)
        erp_file = MOCK_SYSTEM_DIR / "erp_payment_status.jsonl"
        # Prevent an accidental second save if an approval action is retried.
        existing_trace_ids = set()
        if erp_file.is_file():
            for line in erp_file.read_text(encoding="utf-8").splitlines():
                try:
                    existing = json.loads(line)
                    existing_trace_ids.add(existing.get("trace_id"))
                except json.JSONDecodeError:
                    continue
        if result["trace_id"] not in existing_trace_ids:
            append_jsonl(erp_file, {
                "invoice_id": invoice_id,
                "status": result["decision"],
                "reason_code": result["reason_code"],
                "other_reasons": result.get("other_reasons", []),
                "amount": result.get("amount"),
                "trace_id": result["trace_id"],
                "approved_at": result["approval"].get("approved_at"),
            })
        if result["decision"] == "hold":
            outbox = MOCK_SYSTEM_DIR / "outbox"
            outbox.mkdir(parents=True, exist_ok=True)
            email_path = outbox / f"{invoice_id}.md"
            email_path.write_text(write_vendor_hold_email(result, invoice, tools), encoding="utf-8")

    write_output(state.get("output_path"), result)
    return result
