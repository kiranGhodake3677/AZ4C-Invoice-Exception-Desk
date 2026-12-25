"""Deterministic AP policy decision and vendor notification."""
from __future__ import annotations

from typing import Any

from .agents import POLICY_ORDER
from .config import APPROVAL_THRESHOLD
from .tools import DataTools

HOLD_REASONS = {"QTY_SHORT", "PRICE_VARIANCE", "GST_MISMATCH", "MISSING_GRN"}
ESCALATE_REASONS = {"DUPLICATE", "VENDOR_BLOCKED", "BANK_CHANGE_RISK", "UNKNOWN_PO"}
POLICY_SECTIONS = {
    "DUPLICATE": "AP-POL §4.1",
    "VENDOR_BLOCKED": "AP-POL §5.2",
    "BANK_CHANGE_RISK": "AP-POL §5.1",
    "UNKNOWN_PO": "AP-POL §6.2",
    "MISSING_GRN": "AP-POL §6.1",
    "QTY_SHORT": "AP-POL §3.2",
    "PRICE_VARIANCE": "AP-POL §3.3, §3.4",
    "GST_MISMATCH": "AP-POL §3.5",
}
REASON_TEXT = {
    "CLEAN_MATCH": "The invoice passed the PO, goods receipt, price and GST checks.",
    "DUPLICATE": "The vendor, total amount and invoice number/date match an invoice already in the books.",
    "VENDOR_BLOCKED": "The vendor is marked as blocked in the vendor master.",
    "BANK_CHANGE_RISK": "The vendor bank account was changed within 30 days before an invoice above ₹5 lakh.",
    "UNKNOWN_PO": "The purchase order or referenced PO line could not be found in the records.",
    "MISSING_GRN": "No goods receipt note is recorded for this purchase order.",
    "QTY_SHORT": "The invoiced quantity is greater than the quantity recorded as received.",
    "PRICE_VARIANCE": "At least one invoice line is outside the permitted 2% price tolerance.",
    "GST_MISMATCH": "An invoice line GST rate differs from the item master, or invoice GST total is inconsistent.",
}


def build_decision(state: dict[str, Any], tools: DataTools) -> dict[str, Any]:
    intake = state.get("intake") or {}
    invoice_id = state.get("invoice_id", "UNKNOWN")
    try:
        invoice = tools.invoice(invoice_id)
    except Exception as exc:
        return {
            "case_id": state.get("case_id", "unknown"),
            "decision": "escalate",
            "reason_code": "UNKNOWN_PO",
            "amount": None,
            "citations": [invoice_id, "AP-POL §6.2"],
            "needs_human": True,
            "trace_id": state.get("trace_id", ""),
            "other_reasons": [],
            "explanation": "Source records could not be read. The UNKNOWN_PO code is used only as a schema-compatible manual-review fallback; no invoice or PO facts were inferred.",
            "operational_error": f"{type(exc).__name__}: {exc}",
            "lines": [],
        }
    if not invoice:
        return {
            "case_id": state.get("case_id", "unknown"),
            "decision": "escalate",
            "reason_code": "UNKNOWN_PO",
            "amount": None,
            "citations": [invoice_id, "AP-POL §6.2"],
            "needs_human": True,
            "trace_id": state.get("trace_id", ""),
            "other_reasons": [],
            "explanation": "The invoice ID was not found in the source database. No amount was invented.",
            "lines": [],
        }

    found: list[str] = []
    citations: set[str] = {invoice_id, "AP-POL §3.1"}
    line_details: list[dict[str, Any]] = []
    for result in (state.get("agent_results") or {}).values():
        found.extend(result.get("reason_codes") or [])
        citations.update(result.get("citations") or [])
        for detail in result.get("details") or []:
            if detail.get("line_id"):
                line_details.append(detail)

    # This is a second, explicit fail-safe: an unverified or failed agent result
    # blocks auto-payment and makes the AP manager review the otherwise computed result.
    failed_agents = [
        name for name, result in (state.get("agent_results") or {}).items()
        if result.get("status") != "ok"
    ]
    if not intake.get("po_found") and "UNKNOWN_PO" not in found:
        found.append("UNKNOWN_PO")
        citations.add("AP-POL §6.2")

    reasons = sorted(set(code for code in found if code in POLICY_ORDER), key=POLICY_ORDER.index)
    main_reason = reasons[0] if reasons else "CLEAN_MATCH"
    other_reasons = reasons[1:]
    if main_reason in HOLD_REASONS:
        decision = "hold"
    elif main_reason in ESCALATE_REASONS:
        decision = "escalate"
    else:
        decision = "pay"

    amount = round(float(invoice["total"]), 2) if invoice.get("total") is not None else None
    needs_human = decision in {"hold", "escalate"} or (amount is not None and amount > APPROVAL_THRESHOLD)
    if failed_agents or state.get("review_failed") or state.get("source_error") or state.get("policy_error"):
        needs_human = True

    citations.add(str(invoice.get("po_id") or "PO_ID_MISSING"))
    for line in tools.invoice_lines(invoice_id):
        citations.add(str(line.get("line_id")))
    for grn in tools.goods_receipts(str(invoice.get("po_id") or "")):
        citations.add(str(grn.get("grn_id")))
    if reasons:
        citations.update(POLICY_SECTIONS[reason] for reason in reasons)
    else:
        citations.add("AP-POL §3.1")

    # Keep line details compact and avoid duplicate rows from multiple agents.
    by_line: dict[str, dict[str, Any]] = {}
    for detail in line_details:
        line_id = detail.get("line_id")
        if line_id:
            by_line.setdefault(line_id, {}).update(detail)
    lines = list(by_line.values())

    explanation = REASON_TEXT[main_reason]
    if other_reasons:
        explanation += " Other findings: " + ", ".join(other_reasons) + "."
    if failed_agents or state.get("review_failed"):
        explanation += " One or more specialist checks need a manual re-check; automatic payment is blocked."
    if state.get("source_error"):
        explanation += " The source data could not be read; AP must verify the source system before action."
    if state.get("policy_error"):
        explanation += " The AP policy document could not be loaded; a person must verify the governing rule before action."

    return {
        "case_id": state.get("case_id", "unknown"),
        "decision": decision,
        "reason_code": main_reason,
        "amount": amount,
        "citations": sorted(citations),
        "needs_human": bool(needs_human),
        "trace_id": state.get("trace_id", ""),
        "other_reasons": other_reasons,
        "explanation": explanation,
        "lines": lines,
        "agent_plan": state.get("selected_agents", []),
        "agent_findings": state.get("agent_results", {}),
        "review_rounds": state.get("review_round", 0),
        "review_failed": bool(state.get("review_failed", False)),
        "specialist_errors": failed_agents,
        "source_error": state.get("source_error", ""),
        "policy_error": state.get("policy_error", ""),
        "operational_error": state.get("source_error", ""),
    }


def write_vendor_hold_email(result: dict[str, Any], invoice: dict[str, Any], tools: DataTools) -> str:
    """Prepare a mock vendor email. It is written only after AP approval."""
    vendor = tools.vendor(str(invoice.get("vendor_id") or "")) or {}
    details = result.get("lines") or []
    lines = [
        f"# Invoice query: {invoice.get('invoice_id')}",
        "",
        f"**Supplier:** {vendor.get('name', invoice.get('vendor_id'))}",
        f"**Invoice number:** {invoice.get('vendor_invoice_no')}",
        f"**Invoice amount:** ₹{float(invoice.get('total') or 0):,.2f}",
        f"**Status:** On hold ({result.get('reason_code')})",
        "",
        "Dear Supplier,",
        "",
        "We are holding this invoice while the following details are checked:",
        "",
    ]
    if result.get("reason_code") == "MISSING_GRN" or "MISSING_GRN" in result.get("other_reasons", []):
        lines.append("- Please share proof of delivery so our stores team can post or reconcile the goods receipt note.")
    for detail in details:
        if detail.get("invoice_qty") is not None and detail.get("received_qty") is not None and detail.get("invoice_qty") > detail.get("received_qty"):
            lines.append(
                f"- {detail.get('line_id')}: invoiced quantity {detail.get('invoice_qty')}; "
                f"recorded received quantity {detail.get('received_qty')}. Please send a credit note, "
                "corrected invoice or proof of delivery."
            )
        if detail.get("variance_percent") is not None and detail.get("variance_percent", 0) > 2:
            lines.append(
                f"- {detail.get('line_id')}: billed unit price ₹{detail.get('invoice_unit_price')}; "
                f"expected unit price ₹{detail.get('expected_unit_price')}. Please send a corrected invoice "
                "or the signed price revision, if applicable."
            )
        if detail.get("invoice_gst_rate") is not None and detail.get("item_master_gst_rate") is not None and detail.get("invoice_gst_rate") != detail.get("item_master_gst_rate"):
            lines.append(
                f"- {detail.get('line_id')}: invoice GST rate {detail.get('invoice_gst_rate')}%; "
                f"item-master rate {detail.get('item_master_gst_rate')}%. Please send a corrected tax invoice."
            )
    if result.get("reason_code") == "GST_MISMATCH" and len(lines) <= 11:
        lines.append("- Please reconcile the invoice GST total with the line-level GST amounts and send a corrected tax invoice.")
    if result.get("reason_code") == "PRICE_VARIANCE" and len(lines) <= 11:
        lines.append("- Please confirm the agreed unit prices and send a corrected invoice or a signed agreement.")
    lines.extend(["", "We will review the invoice again when the requested documents or correction are received.", "", "Regards,", "Accounts Payable", "Kestrel Auto Components Pvt Ltd"])
    return "\n".join(lines)
