"""Optional Streamlit screen for AP managers to approve paused runs."""
from __future__ import annotations

import streamlit as st

from app.config import DATA_DIR
from app.store import list_pending_runs
from app.workflow import resume_run, start_run

st.set_page_config(page_title="Kestrel AP Approval Desk", page_icon="🧾", layout="wide")
st.title("Kestrel Auto Components — AP Approval Desk")
st.caption("Human approval gate for the LangGraph invoice exception workflow")

with st.sidebar:
    st.subheader("Run an invoice")
    invoice_id = st.text_input("Invoice ID", placeholder="INV-24017")
    if st.button("Review invoice", type="primary", use_container_width=True):
        if not invoice_id.strip():
            st.error("Enter an invoice ID.")
        else:
            try:
                case = {"case_id": f"UI-{invoice_id.strip()}", "input": {"invoice_id": invoice_id.strip()}}
                result = start_run(case, auto_approve=False)
                if result.get("status") == "pending_approval":
                    st.success(f"Paused for approval. Run ID: {result['run_id']}")
                else:
                    st.info(f"Completed: {result.get('decision')} / {result.get('reason_code')}")
            except Exception as exc:
                st.error(f"Could not start run: {type(exc).__name__}: {exc}")
    st.caption(f"Data directory: {DATA_DIR}")

st.subheader("Waiting for approval")
pending = list_pending_runs()
if not pending:
    st.info("No invoices are waiting for AP approval.")
else:
    for row in pending:
        suggestion = row.get("suggestion") or {}
        with st.container(border=True):
            left, right = st.columns([3, 1])
            with left:
                st.markdown(f"**{row['invoice_id']}** · {suggestion.get('decision', 'unknown').upper()} · {suggestion.get('reason_code', '')}")
                amount = suggestion.get("amount")
                st.write(f"Amount: ₹{amount:,.2f}" if amount is not None else "Amount: not available")
                st.write(suggestion.get("explanation", ""))
                with st.expander("Evidence and agent findings"):
                    st.write("Citations", suggestion.get("citations", []))
                    st.json(suggestion.get("agent_findings", {}))
            with right:
                st.caption(f"Run ID: {row['run_id']}")
                note = st.text_input("Approval note", key=f"note-{row['run_id']}")
                if st.button("Approve", key=f"approve-{row['run_id']}", type="primary", use_container_width=True):
                    try:
                        resume_run(row["run_id"], "approve", note=note)
                        st.success("Approved and saved to mock_system/.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Approval failed: {type(exc).__name__}: {exc}")
                if st.button("Reject", key=f"reject-{row['run_id']}", use_container_width=True):
                    try:
                        resume_run(row["run_id"], "reject", note=note)
                        st.warning("Rejected. No mock ERP or vendor email write was made.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Rejection failed: {type(exc).__name__}: {exc}")
                new_decision = st.selectbox(
                    "Change decision to", ["pay", "hold", "escalate"],
                    key=f"decision-{row['run_id']}",
                )
                if st.button("Change and approve", key=f"change-{row['run_id']}", use_container_width=True):
                    try:
                        resume_run(row["run_id"], "change", new_decision=new_decision, note=note)
                        st.success(f"Changed to {new_decision} and saved.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Change failed: {type(exc).__name__}: {exc}")
