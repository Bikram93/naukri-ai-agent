import os
import time
import pandas as pd
import requests
import streamlit as st

DEFAULT_BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8000")

st.set_page_config(
    page_title="Naukri AI Job Agent",
    page_icon="🤖",
    layout="wide",
)

st.title("🤖 Naukri AI Job Application Agent")
st.caption("Configure your profile, launch the Playwright + Gemini agent, and track applied jobs.")

with st.sidebar:
    st.header("⚙️ Settings")
    backend_url = st.text_input("Backend API URL", value=DEFAULT_BACKEND_URL).rstrip("/")
    auto_refresh = st.checkbox("Auto-refresh while running", value=True)
    st.markdown("---")
    st.markdown(
        "**Note:** On your first run, log in manually inside the opened Chromium window within 20 seconds."
    )


def fetch_status(url: str) -> dict | None:
    try:
        resp = requests.get(f"{url}/status", timeout=5)
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as exc:
        st.error(f"Cannot reach backend at `{url}`: {exc}")
        return None


def fetch_jobs(url: str) -> list[dict]:
    try:
        resp = requests.get(f"{url}/jobs", timeout=5)
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException:
        return []


# --- LIVE STATUS ---
status_col, refresh_col = st.columns([4, 1])
status = fetch_status(backend_url)

with status_col:
    if status is not None:
        if status.get("running"):
            st.warning(f"**Status: Running** — {status.get('log', '')}")
        else:
            st.info(f"**Status: Idle** — {status.get('log', '')}")

with refresh_col:
    st.write("")
    if st.button("🔄 Refresh Status", width="stretch"):
        st.rerun()

st.divider()

# --- AGENT CONFIGURATION FORM ---
st.subheader("🎯 Target Role & Profile")
with st.form("agent_form"):
    col1, col2, col3 = st.columns(3)
    with col1:
        domain = st.text_input("Domain", placeholder="e.g. Software Engineering")
        experience = st.text_input("Experience", placeholder="e.g. 3 years")
    with col2:
        role = st.text_input("Role", placeholder="e.g. Python Developer")
        current_ctc = st.text_input("Current CTC", placeholder="e.g. 10 LPA")
    with col3:
        location = st.text_input("Location", placeholder="e.g. Bangalore")
        expected_ctc = st.text_input("Expected CTC", placeholder="e.g. 15 LPA")

    col4, col5 = st.columns(2)
    with col4:
        notice_period = st.text_input("Notice Period", placeholder="e.g. 30 days")
    with col5:
        resume = st.file_uploader("Upload Resume (PDF, optional)", type=["pdf"])

    submitted = st.form_submit_button(
        "🚀 Start AI Agent",
        type="primary",
        disabled=bool(status and status.get("running")),
    )

    if submitted:
        required = {
            "Domain": domain,
            "Role": role,
            "Location": location,
            "Experience": experience,
            "Current CTC": current_ctc,
            "Expected CTC": expected_ctc,
            "Notice Period": notice_period,
        }
        missing = [label for label, val in required.items() if not val.strip()]
        if missing:
            st.error(f"Please fill in required fields: {', '.join(missing)}")
        else:
            payload = {
                "domain": domain.strip(),
                "role": role.strip(),
                "location": location.strip(),
                "experience": experience.strip(),
                "current_ctc": current_ctc.strip(),
                "expected_ctc": expected_ctc.strip(),
                "notice_period": notice_period.strip(),
            }
            files = (
                {"resume": (resume.name, resume.getvalue(), "application/pdf")}
                if resume is not None
                else None
            )
            try:
                with st.spinner("Analyzing profile with Gemini and starting agent..."):
                    resp = requests.post(
                        f"{backend_url}/start-agent",
                        data=payload,
                        files=files,
                        timeout=60,
                    )
                if resp.ok:
                    st.success(resp.json().get("message", "Agent started!"))
                    time.sleep(0.5)
                    st.rerun()
                else:
                    try:
                        detail = resp.json().get("detail", resp.text)
                    except ValueError:
                        detail = resp.text
                    st.error(f"Failed to start agent ({resp.status_code}): {detail}")
            except requests.RequestException as exc:
                st.error(f"Error connecting to backend: {exc}")

st.divider()

# --- APPLIED JOBS TABLE ---
st.subheader("📋 Applied Jobs History")
jobs = fetch_jobs(backend_url)
if jobs:
    df = pd.DataFrame(jobs)
    m1, m2 = st.columns(2)
    m1.metric("Total Applied Jobs", len(df))
    if "match_score" in df.columns and not df["match_score"].dropna().empty:
        m2.metric("Average Match Score", f"{df['match_score'].mean():.1f}%")

    display_cols = [
        c for c in ["title", "company", "domain", "match_score", "applied_at", "link"]
        if c in df.columns
    ]
    st.dataframe(
        df[display_cols],
        width="stretch",
        hide_index=True,
        column_config={
            "link": st.column_config.LinkColumn("Job Link"),
            "match_score": st.column_config.NumberColumn("Match Score", format="%d%%"),
        },
    )
else:
    st.caption("No applied jobs recorded yet.")

if auto_refresh and status and status.get("running"):
    time.sleep(3)
    st.rerun()
