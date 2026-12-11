import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import TypedDict, List

from dotenv import load_dotenv
from fastapi import FastAPI, UploadFile, File, Form, BackgroundTasks, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from google import genai
from langgraph.graph import StateGraph, END
from playwright.async_api import async_playwright, Page
from pydantic import BaseModel
from pypdf import PdfReader

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "jobs.db")
SESSION_DIR = os.path.join(BASE_DIR, "naukri_session")
MODEL_NAME = "gemini-3.8-flash"

# Load environment variables (e.g. GEMINI_API_KEY) from .env next to backend.py
load_dotenv(os.path.join(BASE_DIR, ".env"))

app = FastAPI(title="Naukri AI Agent API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

client = genai.Client()

# Live status tracker for Frontend
AGENT_STATUS = {"running": False, "log": "Idle. Ready to start."}


# --- DATABASE SETUP (Prevent Duplicate Applies) ---
@contextmanager
def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with get_db_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS applied_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT,
                company TEXT,
                link TEXT UNIQUE,
                match_score INTEGER,
                domain TEXT,
                applied_at TEXT
            )
        """)
        conn.commit()


init_db()


def is_already_applied(link: str) -> bool:
    with get_db_connection() as conn:
        cur = conn.execute("SELECT 1 FROM applied_jobs WHERE link = ?", (link,))
        return cur.fetchone() is not None


def save_applied_job(job: dict, score: int, domain: str):
    with get_db_connection() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO applied_jobs (title, company, link, match_score, domain, applied_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                job["title"],
                job["company"],
                job["link"],
                score,
                domain,
                datetime.now().strftime("%Y-%m-%d %H:%M"),
            ),
        )
        conn.commit()


def _slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")


# --- SCHEMAS ---
class CustomProfile(BaseModel):
    skills: List[str]
    tailored_headline: str
    resume_summary: str


class JobEvaluation(BaseModel):
    is_match: bool
    match_score: int
    reason: str


class AgentState(TypedDict):
    profile: dict
    jobs_found: List[dict]
    matched_jobs: List[dict]


# --- LEVEL 1: SEARCH ---
async def search_jobs_node(state: AgentState, page: Page):
    p = state["profile"]
    AGENT_STATUS["log"] = f"🔍 Searching '{p['role']}' in '{p['domain']}' ({p['location']})..."
    query_slug = _slugify(f"{p['role']} {p['domain']}")
    loc_slug = _slugify(p["location"])

    await page.goto(f"https://www.naukri.com/{query_slug}-jobs-in-{loc_slug}")
    await page.wait_for_timeout(4000)
    cards = await page.locator(".srp-jobtuple-wrapper").all()
    jobs = []
    for card in cards[:10]:
        try:
            title_el = card.locator("a.title")
            link = await title_el.get_attribute("href")
            if not link:
                continue
            if not link.startswith("http"):
                link = f"https://www.naukri.com{link if link.startswith('/') else '/' + link}"
            if is_already_applied(link):
                continue
            jobs.append({
                "title": (await title_el.inner_text()).strip(),
                "link": link,
                "company": (await card.locator("a.comp-name").inner_text()).strip(),
                "description": (await card.locator(".job-desc").inner_text()).strip(),
            })
        except Exception:
            continue
    return {"jobs_found": jobs}


# --- LEVEL 2: GEMINI MATCHER ---
def evaluate_jobs_node(state: AgentState):
    p = state["profile"]
    jobs_found = state["jobs_found"]
    AGENT_STATUS["log"] = f"🧠 Evaluating {len(jobs_found)} new jobs with Gemini..."
    matched = []
    for job in jobs_found:
        prompt = f"""
        Evaluate job fit. Domain: {p['domain']}, Role: {p['role']}, Skills: {p['skills']}, Summary: {p['resume_summary']}
        Job: {job['title']} at {job['company']} - {job['description']}
        """
        res = client.models.generate_content(
            model=MODEL_NAME,
            contents=prompt,
            config={"response_mime_type": "application/json", "response_schema": JobEvaluation},
        )
        if not res.text:
            continue
        ev = JobEvaluation.model_validate_json(res.text)
        if ev.is_match and ev.match_score >= 70:
            job["score"] = ev.match_score
            matched.append(job)
    return {"matched_jobs": matched}


async def _click_matching_radio_label(drawer, choice: str) -> bool:
    """Click the radio label matching the Gemini choice without selector injection."""
    labels = await drawer.locator("label").all()
    choice_norm = choice.strip().lower()
    for label in labels:
        text = (await label.inner_text()).strip()
        if text.lower() == choice_norm:
            await label.click()
            return True
    for label in labels:
        text = (await label.inner_text()).strip()
        if choice_norm and (choice_norm in text.lower() or text.lower() in choice_norm):
            await label.click()
            return True
    return False


# --- LEVEL 3: APPLY (TEXT + RADIO BUTTONS) & UPDATE PROFILE ---
async def apply_and_update_node(state: AgentState, page: Page):
    p = state["profile"]
    for job in state["matched_jobs"]:
        AGENT_STATUS["log"] = f"🚀 Applying to {job['title']} at {job['company']}..."
        await page.goto(job["link"])
        await page.wait_for_timeout(3000)

        apply_btn = page.locator("#apply-button")
        if await apply_btn.count() > 0:
            await apply_btn.click()
            await page.wait_for_timeout(2000)

            for _ in range(5):
                drawer = page.locator(".chatbot_Drawer")
                if await drawer.count() == 0 or not await drawer.is_visible():
                    break

                q_text = (await drawer.locator(".botMsg").last.inner_text()).strip()
                # Check for Radio Buttons first
                radios = drawer.locator("input[type='radio']")
                if await radios.count() > 0:
                    labels = await drawer.locator("label").all_inner_texts()
                    res = client.models.generate_content(
                        model=MODEL_NAME,
                        contents=f"Pick the exact matching option from {labels} for question '{q_text}'. Profile: {p}. Return ONLY the option text.",
                    )
                    choice = (res.text or "").strip()
                    if await _click_matching_radio_label(drawer, choice):
                        next_btn = drawer.locator("button:has-text('Save'), button:has-text('Next')").first
                        if await next_btn.count() > 0:
                            await next_btn.click()
                else:
                    # Handle Text Input
                    chat_input = drawer.locator("input[type='text']")
                    if await chat_input.count() > 0:
                        res = client.models.generate_content(
                            model=MODEL_NAME,
                            contents=f"Answer concisely (<10 words) using profile: {p}. Question: {q_text}",
                        )
                        ans = (res.text or "").strip()
                        if ans:
                            await chat_input.fill(ans)
                            await page.keyboard.press("Enter")
                await page.wait_for_timeout(2000)

            save_applied_job(job, job["score"], p["domain"])
            await page.wait_for_timeout(4000)

    # Update Profile Headline
    AGENT_STATUS["log"] = "🔄 Updating Naukri Resume Headline..."
    await page.goto("https://www.naukri.com/mnjuser/profile")
    await page.wait_for_timeout(3000)
    edit_btn = page.locator(".resumeHeadline .edit")
    if await edit_btn.count() > 0:
        await edit_btn.click()
        await page.wait_for_timeout(1000)
        textarea = page.locator("#resumeHeadlineTxt")
        if await textarea.count() > 0:
            await textarea.fill(p["tailored_headline"])
            await page.locator("button:has-text('Save')").click()

    return state


# --- BACKGROUND RUNNER ---
async def execute_workflow(profile_data: dict):
    AGENT_STATUS["running"] = True
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch_persistent_context(
                user_data_dir=SESSION_DIR,
                headless=False,
            )
            page = await browser.new_page()
            await page.goto("https://www.naukri.com/nlogin/login")
            AGENT_STATUS["log"] = "⚠️ Waiting 20s (Log in manually if first time)..."
            await page.wait_for_timeout(20000)

            async def search_node(state: AgentState):
                return await search_jobs_node(state, page)

            async def apply_node(state: AgentState):
                return await apply_and_update_node(state, page)

            workflow = StateGraph(AgentState)
            workflow.add_node("search", search_node)
            workflow.add_node("evaluate", evaluate_jobs_node)
            workflow.add_node("apply_update", apply_node)
            workflow.set_entry_point("search")
            workflow.add_edge("search", "evaluate")
            workflow.add_edge("evaluate", "apply_update")
            workflow.add_edge("apply_update", END)

            app_graph = workflow.compile()
            await app_graph.ainvoke({"profile": profile_data, "jobs_found": [], "matched_jobs": []})
            await browser.close()
        AGENT_STATUS["log"] = "✅ Completed! Check applied jobs table below."
    except Exception as e:
        AGENT_STATUS["log"] = f"❌ Error: {str(e)}"
    finally:
        AGENT_STATUS["running"] = False


# --- API ENDPOINTS ---
@app.post("/start-agent")
async def start_agent(
    background_tasks: BackgroundTasks,
    domain: str = Form(...),
    role: str = Form(...),
    location: str = Form(...),
    experience: str = Form(...),
    current_ctc: str = Form(...),
    expected_ctc: str = Form(...),
    notice_period: str = Form(...),
    resume: UploadFile = File(None),
):
    if AGENT_STATUS["running"]:
        return {"message": "Agent is already running!"}

    resume_text = ""
    if resume:
        try:
            reader = PdfReader(resume.file)
            resume_text = "\n".join((page.extract_text() or "") for page in reader.pages)
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Failed to read resume PDF: {e}")

    prompt = f"""
    Extract skills, write a 2-sentence summary, and create a Naukri headline (<200 chars) for Domain='{domain}', Role='{role}'.
    Resume: {resume_text[:4000] if resume_text else 'Infer standard skills.'}
    """
    try:
        res = client.models.generate_content(
            model=MODEL_NAME,
            contents=prompt,
            config={"response_mime_type": "application/json", "response_schema": CustomProfile},
        )
        ai_profile = CustomProfile.model_validate_json(res.text).model_dump()
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Gemini API error: {e}")

    ai_profile.update({
        "domain": domain,
        "role": role,
        "location": location,
        "experience": experience,
        "current_ctc": current_ctc,
        "expected_ctc": expected_ctc,
        "notice_period": notice_period,
    })

    AGENT_STATUS["running"] = True
    AGENT_STATUS["log"] = "🚀 Launching browser workflow..."
    background_tasks.add_task(execute_workflow, ai_profile)
    return {"message": "Agent started successfully!"}


@app.get("/status")
def get_status():
    return AGENT_STATUS


@app.get("/jobs")
def get_jobs():
    with get_db_connection() as conn:
        rows = conn.execute("SELECT * FROM applied_jobs ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]