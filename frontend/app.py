"""Submit new tickets to the FastAPI service and display the evidence."""

import os

import httpx
import streamlit as st

API_URL = os.getenv("TICKET_API_URL", "http://127.0.0.1:8000").rstrip("/")

st.set_page_config(page_title="IT Ticket Assistant")
st.title("IT Ticket Assistant")


def post(path: str, payload: dict) -> dict | None:
    try:
        response = httpx.post(f"{API_URL}{path}", json=payload, timeout=60)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPStatusError as exc:
        detail = exc.response.json().get("detail", "") if "application/json" in (
            exc.response.headers.get("content-type", "")
        ) else ""
        st.error(detail if isinstance(detail, str) and detail else
                 f"Request failed (HTTP {exc.response.status_code}). Check the form and try again.")
    except httpx.RequestError:
        st.error("Could not reach FastAPI. Check that the backend is running.")
    return None


def load_resolution_timing() -> dict | None:
    try:
        response = httpx.get(f"{API_URL}/api/metrics", timeout=3)
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError):
        return None


def show_mttr() -> None:
    timing = st.session_state.get("resolution_timing")
    seconds = timing["assisted_mttr_seconds"] if timing else None
    st.metric("MTTR", f"{seconds / 60:.2f} min" if seconds is not None else "—")
    if seconds is not None:
        st.caption(f'Average submission-to-approval time across {timing["resolved_tickets"]} approved tickets.')
    elif timing is not None:
        st.caption("MTTR appears after the first ticket is approved.")
    else:
        st.caption("Resolution timing is currently unavailable.")


with st.form("ticket"):
    title = st.text_input("Ticket title", max_chars=200)
    description = st.text_area("Describe the issue", max_chars=3000)
    submitted = st.form_submit_button("Analyze ticket")

if submitted:
    if not title.strip() or not description.strip():
        st.warning("Enter both a title and a description.")
        st.stop()
    with st.spinner("Searching resolved tickets…"):
        analysis = post("/api/tickets/analyze", {"title": title, "description": description})
    if analysis is not None:
        st.session_state["ticket_analysis"] = analysis
        st.session_state["resolution_timing"] = load_resolution_timing()
        st.session_state.pop("ticket_approval", None)

if result := st.session_state.get("ticket_analysis"):
    ticket_id = result["ticket_id"]
    st.caption(f"Ticket ID: {ticket_id}")
    category = result["category"] or "Uncategorized"
    subcategory = result["subcategory"]
    st.write("**Category**", f"{category} / {subcategory}" if subcategory else category)
    if result["status"] == "needs_review":
        st.warning(result["message"])

    if recommendation := result["recommendation"]:
        st.subheader("Suggested fix")
        st.write(recommendation["resolution"])
        for citation in recommendation["citations"]:
            st.write(f'**{citation["ticket_id"]}**')
            st.text(citation["quote"])

    if result["matches"]:
        st.subheader("Historical matches")
        for match in result["matches"]:
            with st.expander(f'{match["id"]} · {match["title"]} · {match["similarity"]:.2f}'):
                st.text(match["resolution"])

    show_mttr()

    st.subheader("Analyst review")
    with st.form(f"feedback-{ticket_id}"):
        feedback = st.selectbox("Feedback", ["Useful", "Incorrect", "Unresolved"])
        note = st.text_area("Feedback note", max_chars=2000)
        if st.form_submit_button("Save feedback"):
            if post(f"/api/tickets/{ticket_id}/feedback", {
                "feedback": feedback.lower(), "note": note,
            }) is not None:
                st.success("Feedback saved.")

    if approval := st.session_state.get("ticket_approval"):
        st.success(f'Approved and added to history as {approval["historical_id"]}.')
    else:
        with st.form(f"approval-{ticket_id}"):
            category = st.text_input("Confirmed category", value=result["category"] or "", max_chars=100)
            subcategory = st.text_input(
                "Confirmed subcategory", value=result["subcategory"] or "", max_chars=100
            )
            priority = st.selectbox("Confirmed priority", ["unspecified", "low", "medium", "high"])
            resolution = st.text_area("What actually resolved the issue?", max_chars=6000)
            confirmed = st.checkbox("I confirmed the category and resolution.")
            if st.form_submit_button("Approve and add to history"):
                if not confirmed or not all(
                    value.strip() for value in (category, subcategory, resolution)
                ):
                    st.error("Enter the category, subcategory, and resolution, then confirm them.")
                elif approved := post(f"/api/tickets/{ticket_id}/approve", {
                    "category": category, "subcategory": subcategory,
                    "priority": priority, "resolution": resolution,
                }):
                    st.session_state["ticket_approval"] = approved
                    st.session_state["resolution_timing"] = load_resolution_timing()
                    st.rerun()
