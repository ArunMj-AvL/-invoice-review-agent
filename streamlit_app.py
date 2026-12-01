"""Streamlit front end for the invoice review workflow.

    streamlit run streamlit_app.py

It is a thin screen on top of the same LangGraph workflow the command line uses. Nothing here makes a
payment: "approve" only writes a record to a local audit log.
"""

import os
import time
from pathlib import Path

import streamlit as st

try:  # optional: OPENAI_API_KEY etc. from .env
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

os.environ.setdefault("USE_MOCK_LLM", "1")  # the demo must work without an API key

from app import ui_helpers as ui  # noqa: E402
from app.approval import AuditLog, case_id_for  # noqa: E402
from app.graph import create_app, make_checkpointer, resume_case, run_case, summarize  # noqa: E402
from app.rules_loader import get_rules  # noqa: E402

st.set_page_config(page_title="Invoice Review Assistant", page_icon="🧾", layout="wide")

ROOT = Path(__file__).resolve().parent
DATA_ROOT = ROOT / "demo_data"
BANNERS = {"success": st.success, "warning": st.warning, "error": st.error, "info": st.info}


@st.cache_resource(show_spinner=False)
def get_workflow(run_id: str):
    """One workflow + checkpoint database + audit log per demo run."""
    folder = DATA_ROOT / run_id
    folder.mkdir(parents=True, exist_ok=True)
    audit = AuditLog(folder / "audit_log.jsonl")
    _, graph = create_app(make_checkpointer(str(folder / "checkpoints.sqlite")), audit_log=audit)
    return graph, audit


def case_snapshot(graph, invoice_id):
    """Stored state of one case (or None if it was never run)."""
    snapshot = graph.get_state({"configurable": {"thread_id": case_id_for(invoice_id)}})
    if snapshot is None or not snapshot.values:
        return None
    values = snapshot.values
    out = summarize(snapshot)
    out["case_facts"] = values.get("case_facts") or {}
    out["crew_memo"] = values.get("crew_memo")
    out["autogen_review"] = values.get("autogen_review")
    out["audit_entry"] = values.get("audit_entry")
    return out


def render_case(graph, invoice_id, snap):
    icon, title, meaning, kind = ui.decision_info(snap.get("decision"))
    BANNERS.get(kind, st.info)(f"### {icon} {title}\n\n{meaning}")

    total = ui.inr((snap.get("case_facts") or {}).get("invoice_total_inr"))
    c1, c2, c3 = st.columns(3)
    c1.metric("Invoice", snap.get("invoice_id") or "-")
    c2.metric("Invoice total", total)
    c3.metric("Status", ui.status_text(snap.get("final_status")))

    if snap.get("explanation"):
        st.markdown(f"**Summary:** {snap['explanation']}")
    if snap.get("next_action"):
        st.markdown(f"**Next step:** {snap['next_action']}")

    left, right = st.columns(2)
    with left:
        st.markdown("**What the checks found**")
        lines = ui.reason_lines(snap.get("reasons") or [])
        if lines:
            for line in lines:
                st.markdown(f"- {line}")
        else:
            st.markdown("- Nothing: every check passed.")
        st.markdown("**Policy rules applied**")
        for line in ui.clause_lines(snap.get("policy_clauses") or []):
            st.markdown(f"- {line}")
    with right:
        st.markdown("**Three-way match**")
        st.dataframe(ui.match_table(snap.get("case_facts") or {}), hide_index=True)
        st.markdown("**Evidence rows**")
        st.code(", ".join(snap.get("evidence") or []) or "-", language=None)

    with st.expander("Specialist helpers (advice only, they never change the decision)"):
        st.write(f"CrewAI investigation: {ui.specialist_text(snap.get('crew_status'))}")
        st.write(f"AutoGen dispute review: {ui.specialist_text(snap.get('autogen_status'))}")
        st.write(f"Explanation written by: {snap.get('explanation_source') or '-'}")
        if snap.get("crew_memo"):
            st.markdown("**Investigation memo**")
            st.write(snap["crew_memo"].get("memo"))
        if snap.get("autogen_review"):
            review = snap["autogen_review"]
            st.markdown(f"**Dispute review:** {review.get('verdict')}: {review.get('summary')}")
            for concern in review.get("concerns") or []:
                st.markdown(f"- {concern}")
    with st.expander("Step-by-step trace"):
        st.code("\n".join(snap.get("trace") or []), language=None)

    if snap.get("status") == "AWAITING_APPROVAL":
        st.divider()
        st.subheader("Your decision")
        st.caption("Approving only writes a record to the local audit log. No payment is made.")
        with st.form(f"approval_{invoice_id}"):
            actor = st.text_input("Your name (required)")
            note = st.text_area("Comment (optional)", height=70)
            col_a, col_b = st.columns(2)
            approve = col_a.form_submit_button("✅ Approve", type="primary")
            reject = col_b.form_submit_button("❌ Reject")
        if approve or reject:
            if not actor.strip():
                st.error("Please enter your name so the decision can be recorded.")
            else:
                with st.spinner("Recording your decision..."):
                    resume_case(graph, invoice_id, "approve" if approve else "reject", actor.strip(), note)
                st.rerun()
    elif snap.get("audit_entry"):
        with st.expander("Audit record that was written"):
            st.json(snap["audit_entry"])


def main():
    rules = get_rules()
    run_id = st.session_state.setdefault("run_id", "default")
    graph, audit = get_workflow(run_id)

    with st.sidebar:
        st.title("🧾 Invoice Review")
        mock = os.getenv("USE_MOCK_LLM") == "1"
        st.markdown("**Mode:** " + ("Mock models (no API key needed)" if mock else "Live models"))
        st.markdown(f"**Rules engine:** `{rules.__name__}`")
        st.caption("This tool only recommends. It never makes a payment or sends anything to a vendor.")
        if st.button("Start a fresh demo"):
            st.session_state["run_id"] = time.strftime("%Y%m%d-%H%M%S")
            st.rerun()
        st.caption(f"Saved in demo_data/{run_id}")

    st.title("Invoice Review Assistant")
    st.caption("Pick an invoice, see the recommendation and the reasons, and approve or reject when a person is needed.")

    ids = ui.sorted_invoice_ids(rules.load_data())
    tab_review, tab_all, tab_audit, tab_about = st.tabs(
        ["Review an invoice", "All invoices", "Audit log", "How it works"]
    )

    with tab_review:
        col_pick, col_note = st.columns([1, 2])
        invoice_id = col_pick.selectbox("Invoice", ids, key="invoice_pick")
        comment = col_note.text_input("Comment for the reviewer (optional)", key="invoice_comment")
        if st.button("Run review", type="primary", key="run_one"):
            with st.spinner("Checking the invoice..."):
                try:
                    result = run_case(graph, invoice_id, comment)
                    if result.get("replayed"):
                        st.info("This invoice was already reviewed, so the saved result is shown. Nothing was run twice.")
                except Exception as exc:  # show a friendly message instead of a stack trace
                    st.error(f"Something went wrong while reviewing {invoice_id}: {exc}")
        snap = case_snapshot(graph, invoice_id)
        if snap is None:
            st.info("Choose an invoice and press **Run review**.")
        else:
            render_case(graph, invoice_id, snap)

    with tab_all:
        if st.button("Run all invoices", type="primary", key="run_all"):
            bar = st.progress(0.0)
            for index, inv in enumerate(ids, start=1):
                try:
                    run_case(graph, inv)
                except Exception as exc:
                    st.error(f"{inv} failed: {exc}")
                bar.progress(index / len(ids))
        snaps = [s for s in (case_snapshot(graph, inv) for inv in ids) if s]
        if not snaps:
            st.info("No invoices reviewed yet. Press **Run all invoices**, or review them one at a time.")
        else:
            stats = ui.counts(snaps)
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Reviewed", stats["reviewed"])
            m2.metric("Waiting for a person", stats["waiting"])
            m3.metric("Cleared / approved", stats["cleared"])
            m4.metric("Rejected", stats["rejected"])
            st.dataframe(ui.cases_table(snaps), hide_index=True)
            st.caption("To approve or reject a waiting invoice, open it in the **Review an invoice** tab.")

    with tab_audit:
        entries = audit.read_all()
        if not entries:
            st.info("The audit log is empty. A record is written when a case is cleared, rejected or approved.")
        else:
            st.dataframe(ui.audit_rows(entries), hide_index=True)
            raw = "\n".join(__import__("json").dumps(e, sort_keys=True) for e in entries)
            st.download_button("Download audit_log.jsonl", raw, file_name="audit_log.jsonl", mime="application/json")

    with tab_about:
        st.markdown(
            "**How a recommendation is made**\n\n"
            "1. Plain rules check the invoice against the purchase order, the goods receipt and the vendor list.\n"
            "2. Only those rules decide. AI helpers (CrewAI, AutoGen, LangChain) explain or give a second opinion "
            "but can never change the decision.\n"
            "3. If a person is needed, the workflow **pauses** and waits for you. Nothing is recorded as approved until you decide.\n"
            "4. Every outcome is written once to a local audit log, even if the same request is sent twice.\n\n"
            "**What each result means**"
        )
        for decision, (icon, title, meaning, _) in ui.DECISION_INFO.items():
            st.markdown(f"- {icon} **{title}**: {meaning}")
        diagram = ROOT / "docs" / "architecture_graph.png"
        if diagram.exists():
            st.image(str(diagram), caption="Workflow graph")


main()
