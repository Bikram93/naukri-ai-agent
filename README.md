# Naukri AI Job Agent

An automated job search and application assistant for Naukri.com powered by **FastAPI**, **LangGraph**, **Playwright**, **Google Gemini**, and **Streamlit**.

## Overview

The application splits into a FastAPI + LangGraph backend (`backend.py`) and a Streamlit UI (`frontend.py`):

1. **Profile & Resume Analysis**: Accepts target role details and an optional PDF resume (`pypdf`), then uses Gemini (`gemini-3.8-flash`) to extract skills, a 2-sentence summary, and a tailored Naukri headline (`< 200` characters).
2. **Automated Workflow (`LangGraph` + `Playwright`)**:
   - **Search (`search_jobs_node`)**: Opens Naukri search results for the role/domain/location in a persistent Chromium browser (`naukri_session/`) and inspects up to 10 job cards, skipping links already recorded in `jobs.db`.
   - **Evaluate (`evaluate_jobs_node`)**: Scores each job against the candidate profile with Gemini (`JobEvaluation` JSON schema) and keeps matches with `is_match == true` and `match_score >= 70`.
   - **Apply & Update (`apply_and_update_node`)**: Clicks `#apply-button` on matched jobs, answers `.chatbot_Drawer` radio/text prompts via Gemini, records applications in SQLite, and updates the Naukri Resume Headline on `https://www.naukri.com/mnjuser/profile`.
3. **Dashboard (`Streamlit`)**: Provides a form to launch the agent, live status polling (`/status`), and an Applied Jobs History table (`/jobs`).

## Project Structure

```text
naukri-ai-agent/
├── .gitignore        # Excludes secrets, Python caches, SQLite DB, and browser session data
├── README.md         # Project documentation and setup guide
├── backend.py        # FastAPI app, SQLite helpers, and LangGraph + Playwright + Gemini workflow
├── frontend.py       # Streamlit UI for configuration, live status, and applied jobs history
├── jobs.db           # SQLite database (auto-created by backend.py on startup; git-ignored)
├── .env              # Environment variables (e.g., GEMINI_API_KEY; git-ignored)
└── naukri_session/   # Persistent Chromium profile for Naukri login session (git-ignored)
```

## Prerequisites

- **Python 3.11+**
- A **Google Gemini API key**
- **Chromium** installed for Playwright

### Install Dependencies

```bash
pip install fastapi uvicorn streamlit langgraph playwright google-genai pydantic pypdf python-dotenv pandas requests
playwright install chromium
```

## Configuration

Create a `.env` file in the project root (next to `backend.py`):

```env
GEMINI_API_KEY=your_gemini_api_key_here
```

Optional environment variable for `frontend.py`:

```env
BACKEND_URL=http://127.0.0.1:8000
```

> **Note:** `.gitignore` automatically excludes `.env`, `jobs.db`, `naukri_session/`, `__pycache__/`, and virtual environments from Git tracking so API keys, browser cookies, and local application history stay private.

## Starting the Application & Agent

### 1. Start the Backend and Frontend Servers

Open two terminals in the project root (`E:\imbk\react\naukri-ai-agent`):

1. **Terminal 1 — Start the FastAPI backend**

   ```bash
   uvicorn backend:app --reload
   ```

   Serves the API at `http://127.0.0.1:8000` (interactive docs at `http://127.0.0.1:8000/docs`).

2. **Terminal 2 — Start the Streamlit frontend**

   ```bash
   streamlit run frontend.py
   ```

   Opens the dashboard in your browser (usually `http://localhost:8501`).

### 2. Start the AI Agent

**Option A — Via the Streamlit UI (recommended)**
1. Confirm the top banner shows **Status: Idle** (and **Backend API URL** in the sidebar points to `http://127.0.0.1:8000`).
2. Fill in all required fields under **Target Role & Profile**:
   - `Domain`, `Role`, `Location`, `Experience`, `Current CTC`, `Expected CTC`, `Notice Period`
3. *(Optional)* Upload a PDF resume (`Upload Resume (PDF, optional)`).
4. Click **🚀 Start AI Agent**.
5. When the Chromium window opens (`headless=False`), log in manually on Naukri within the **20-second** wait window on your first run. Subsequent runs reuse the session stored in `naukri_session/`.

**Option B — Via `curl` (`POST /start-agent`)**

```bash
curl -X POST http://127.0.0.1:8000/start-agent \
  -F "domain=Software Engineering" \
  -F "role=Python Developer" \
  -F "location=Bangalore" \
  -F "experience=3 years" \
  -F "current_ctc=10 LPA" \
  -F "expected_ctc=15 LPA" \
  -F "notice_period=30 days"
```

*(Add `-F "resume=@path/to/resume.pdf"` to include a PDF resume.)*

---

## Stopping the Agent & Servers

- **Normal agent completion**: The workflow stops automatically once `search` → `evaluate` → `apply_update` finishes and resets `running` to `false` (`✅ Completed! Check applied jobs table below.`).
- **Force-stop an in-progress agent**: `backend.py` runs `execute_workflow` as a FastAPI background task and does **not** currently expose a `/stop-agent` endpoint or UI cancel button. To abort a run early:
  1. Press `Ctrl+C` in **Terminal 1** (`uvicorn`) to stop the backend process.
  2. Close the opened Chromium browser window if it is still open.
- **Stop the Streamlit UI**: Press `Ctrl+C` in **Terminal 2** (`streamlit`).

---

## Testing the Agent (All Steps)

There is currently no automated unit test suite in the repository; use the steps below to verify each layer end to end.

### Step 1: Verify Syntax, Dependencies, and `.env`

```bash
python -m py_compile backend.py frontend.py
python -c "import fastapi, uvicorn, streamlit, langgraph, playwright, google.genai, pypdf, dotenv, pandas, requests; print('All imports OK')"
```

Ensure `.env` exists next to `backend.py` and contains a valid `GEMINI_API_KEY`.

### Step 2: Verify the Backend API

With `uvicorn backend:app --reload` running:

1. **Check status endpoint** (should show `running: false`):
   ```bash
   curl http://127.0.0.1:8000/status
   ```
   Expected response:
   ```json
   {"running": false, "log": "Idle. Ready to start."}
   ```

2. **Check jobs history endpoint** (should return `[]` or stored rows from `jobs.db`):
   ```bash
   curl http://127.0.0.1:8000/jobs
   ```

3. *(Optional)* Open `http://127.0.0.1:8000/docs` in a browser to inspect all FastAPI schemas and endpoints.

### Step 3: Verify the Frontend UI

With `streamlit run frontend.py` running:

1. Confirm **Status: Idle** appears without a backend connection error.
2. Submit the form with empty fields and confirm validation shows `Please fill in required fields: ...`.

### Step 4: Run an End-to-End Agent Test

1. Submit the profile form (with or without a PDF resume) from the Streamlit UI or via `POST /start-agent`.
2. Watch status updates in the UI (with **Auto-refresh while running** enabled) or poll `GET /status` to confirm each stage executes:
   - `🚀 Launching browser workflow...`
   - `⚠️ Waiting 20s (Log in manually if first time)...`
   - `🔍 Searching '<role>' in '<domain>' (<location>)...`
   - `🧠 Evaluating <N> new jobs with Gemini...`
   - `🚀 Applying to <title> at <company>...` *(for matches scoring `>= 70`)*
   - `🔄 Updating Naukri Resume Headline...`
   - `✅ Completed! Check applied jobs table below.`
3. Verify persistence after completion:
   - Check `GET /jobs` and the **Applied Jobs History** table in Streamlit.
   - Optionally inspect `jobs.db` directly:
     ```bash
     python -c "import sqlite3; conn = sqlite3.connect('jobs.db'); print(conn.execute('SELECT title, company, match_score, applied_at FROM applied_jobs ORDER BY id DESC LIMIT 5').fetchall())"
     ```
   - Re-running with the same search verifies duplicate protection (already-applied URLs in `applied_jobs` are skipped).

## API Endpoints

| Method | Path | Description |
| --- | --- | --- |
| `POST` | `/start-agent` | Multipart form endpoint (`domain`, `role`, `location`, `experience`, `current_ctc`, `expected_ctc`, `notice_period`, optional `resume` PDF) that builds the Gemini profile and starts the background workflow. |
| `GET` | `/status` | Returns current agent state (`{"running": bool, "log": str}`). |
| `GET` | `/jobs` | Returns all rows from `applied_jobs` ordered by newest first. |

## Database

`backend.py` initializes `jobs.db` with the `applied_jobs` table:

- `id` (`INTEGER PRIMARY KEY AUTOINCREMENT`)
- `title` (`TEXT`)
- `company` (`TEXT`)
- `link` (`TEXT UNIQUE`) — prevents duplicate applications to the same job URL
- `match_score` (`INTEGER`)
- `domain` (`TEXT`)
- `applied_at` (`TEXT`)
