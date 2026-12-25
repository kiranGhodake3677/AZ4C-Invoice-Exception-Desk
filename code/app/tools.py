"""All database and document access lives here; agents do not read files directly."""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .config import DATA_DIR


class DataTools:
    def __init__(self, data_dir: Path | str | None = None):
        # Workflow state/checkpoint payloads may deserialize paths as strings.
        # Normalize both Path and str inputs before using Path methods.
        self.data_dir = Path(data_dir or DATA_DIR).resolve()
        self.database = self.data_dir / "data" / "ap.sqlite"
        self.docs = self.data_dir / "docs"

    def _query(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        if not self.database.is_file():
            raise FileNotFoundError(f"SQLite data file not found: {self.database}")
        with closing(sqlite3.connect(f"file:{self.database.as_posix()}?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        rows = self._query(sql, params)
        return rows[0] if rows else None

    def invoice(self, invoice_id: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM invoices WHERE invoice_id = ?", (invoice_id,))

    def invoice_lines(self, invoice_id: str) -> list[dict[str, Any]]:
        return self._query(
            "SELECT * FROM invoice_lines WHERE invoice_id = ? ORDER BY line_no",
            (invoice_id,),
        )

    def vendor(self, vendor_id: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM vendors WHERE vendor_id = ?", (vendor_id,))

    def purchase_order(self, po_id: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM purchase_orders WHERE po_id = ?", (po_id,))

    def po_lines(self, po_id: str) -> list[dict[str, Any]]:
        return self._query("SELECT * FROM po_lines WHERE po_id = ? ORDER BY line_no", (po_id,))

    def goods_receipts(self, po_id: str) -> list[dict[str, Any]]:
        return self._query(
            "SELECT * FROM goods_receipts WHERE po_id = ? ORDER BY received_date, grn_id",
            (po_id,),
        )

    def receipt_lines(self, grn_ids: list[str], po_line_no: int, item_code: str) -> list[dict[str, Any]]:
        if not grn_ids:
            return []
        marks = ",".join("?" for _ in grn_ids)
        return self._query(
            f"SELECT * FROM grn_lines WHERE grn_id IN ({marks}) AND po_line_no = ? AND item_code = ?",
            (*grn_ids, po_line_no, item_code),
        )

    def item(self, item_code: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM items WHERE item_code = ?", (item_code,))

    def invoices_for_vendor(self, vendor_id: str, except_invoice_id: str) -> list[dict[str, Any]]:
        return self._query(
            "SELECT invoice_id, vendor_invoice_no, invoice_date, total FROM invoices "
            "WHERE vendor_id = ? AND invoice_id <> ?",
            (vendor_id, except_invoice_id),
        )

    def agreement_text(self, vendor_id: str) -> str:
        path = self.docs / "vendor_agreements" / f"{vendor_id}.md"
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    def vendor_email_text(self, invoice_id: str) -> str:
        path = self.docs / "vendor_emails" / f"{invoice_id}.md"
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    def ap_policy_text(self) -> str:
        path = self.docs / "ap_policy.md"
        if not path.is_file():
            raise FileNotFoundError(f"AP policy document not found: {path}")
        return path.read_text(encoding="utf-8")

    def intake(self, invoice_id: str) -> dict[str, Any]:
        """Minimal tool result used by the orchestrator to choose its team."""
        invoice = self.invoice(invoice_id)
        if not invoice:
            return {"invoice_id": invoice_id, "invoice_found": False}
        vendor = self.vendor(str(invoice.get("vendor_id") or ""))
        po = self.purchase_order(str(invoice.get("po_id") or ""))
        receipts = self.goods_receipts(str(invoice.get("po_id") or "")) if po else []
        email_path = self.docs / "vendor_emails" / f"{invoice_id}.md"
        agreement_path = self.docs / "vendor_agreements" / f"{invoice.get('vendor_id')}.md"
        changed_days = None
        changed_on = (vendor or {}).get("bank_account_changed_on")
        if changed_on and invoice.get("invoice_date"):
            try:
                changed_days = (date.fromisoformat(invoice["invoice_date"]) - date.fromisoformat(changed_on)).days
            except ValueError:
                changed_days = None
        return {
            "invoice_id": invoice_id,
            "invoice_found": True,
            "vendor_id": invoice.get("vendor_id"),
            "vendor_status": (vendor or {}).get("status"),
            "invoice_total": invoice.get("total"),
            "invoice_date": invoice.get("invoice_date"),
            "po_id": invoice.get("po_id"),
            "po_found": bool(po),
            "grn_count": len(receipts),
            "bank_change_days_before_invoice": changed_days,
            "vendor_risk_relevant": bool(
                vendor and (
                    str(vendor.get("status", "")).lower() == "blocked"
                    or (changed_days is not None and 0 <= changed_days <= 30 and float(invoice.get("total") or 0) > 500000)
                )
            ),
            "has_vendor_email": email_path.is_file(),
            "has_agreement_document": agreement_path.is_file(),
            "line_count": len(self.invoice_lines(invoice_id)),
            "received_via": invoice.get("received_via"),
        }

    @staticmethod
    def parse_signed_agreements(text: str) -> list[dict[str, Any]]:
        """Extract only signed structured price rows; document prose is untrusted."""
        if not text or not re.search(r"Status:\*{0,2}\s*Signed by both parties", text, re.IGNORECASE):
            return []
        id_match = re.search(r"Price revision agreement\s+(AGR-\d+)", text, re.IGNORECASE)
        if not id_match:
            return []
        agreement_id = id_match.group(1)
        agreements: list[dict[str, Any]] = []
        for line in text.splitlines():
            if "|" not in line or not re.search(r"IT-\d+", line):
                continue
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if len(cells) < 4 or not re.fullmatch(r"IT-\d+", cells[0]):
                continue
            price_match = re.search(r"₹\s*([0-9,]+(?:\.\d{1,2})?)", cells[2])
            date_match = re.search(r"(\d{1,2}\s+[A-Za-z]+\s+\d{4}|\d{4}-\d{2}-\d{2})", cells[3])
            if not price_match or not date_match:
                continue
            raw_date = date_match.group(1)
            try:
                effective = date.fromisoformat(raw_date) if "-" in raw_date else date.fromisoformat(
                    datetime.strptime(raw_date, "%d %B %Y").date().isoformat()
                )
            except ValueError:
                continue
            agreements.append({
                "agreement_id": agreement_id,
                "item_code": cells[0],
                "unit_price": float(price_match.group(1).replace(",", "")),
                "effective_from": effective.isoformat(),
                "signed": True,
            })
        return agreements
