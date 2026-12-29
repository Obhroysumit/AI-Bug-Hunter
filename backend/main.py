import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from google import genai
from google.genai import errors, types
from sqlalchemy import text
from sqlalchemy.orm import Session

from database import Base, SessionLocal, engine
from models import Bug, CodeScan

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash")
MAX_RETRIES = 3
RETRYABLE = {408, 500, 502, 503, 504}
MIME_TYPES = {".png": "image/png", ".jpg": "image/jpeg",
              ".jpeg": "image/jpeg", ".webp": "image/webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024

APP_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = APP_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

Base.metadata.create_all(bind=engine)
app = FastAPI(title="AI Bug Hunter API", version="3.1.0")

origins = ["http://localhost:5173",
           "https://ai-bug-hunter-frontend.onrender.com"]
origins += [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=list(set(origins)),
                   allow_credentials=True, allow_methods=["*"], allow_headers=["*"])


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def load_json(value):
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return {}


def bug_data(bug):
    return {"id": bug.id, "title": bug.title, "description": bug.description,
            "screenshot": bug.screenshot, "status": bug.status,
            "ai_analysis": bug.ai_analysis}


def scan_data(scan):
    return {"id": scan.id, "language": scan.language, "code": scan.code,
            "result": load_json(scan.scan_result), "created_at": scan.created_at}


def find_or_404(db, model, item_id, name):
    item = db.query(model).filter(model.id == item_id).first()
    if not item:
        raise HTTPException(404, f"{name} not found.")
    return item


def screenshot_path(bug):
    if not bug.screenshot:
        return None
    path = UPLOAD_DIR / Path(bug.screenshot).name
    return path if path.is_file() else None


def generate_ai_json(contents):
    if not GEMINI_API_KEY:
        raise HTTPException(500, "Gemini API key is missing. Configure GEMINI_API_KEY.")
    client = genai.Client(api_key=GEMINI_API_KEY)

    for attempt in range(MAX_RETRIES):
        try:
            response = client.models.generate_content(
                model=GEMINI_MODEL, contents=contents,
                config={"response_mime_type": "application/json"})
            raw = (response.text or "").strip()
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.IGNORECASE)
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise ValueError("AI response is not a JSON object")
            return result
        except errors.APIError as e:
            code = getattr(e, "code", None)
            logger.error("Gemini API error %s: %s", code, e)
            if code == 429:
                raise HTTPException(429, "Gemini API quota or rate limit exceeded.")
            if code not in RETRYABLE:
                raise HTTPException(502, "Gemini request failed. Check API key and model name.")
            if attempt < MAX_RETRIES - 1:
                time.sleep(2 ** (attempt + 1))
        except Exception:
            logger.exception("Invalid Gemini response")
            raise HTTPException(502, "Unable to process the Gemini AI response.")

    raise HTTPException(503, "Gemini AI is temporarily unavailable. Try again later.")


@app.get("/")
def home():
    return {"message": "AI Bug Hunter API is running", "version": "3.1.0"}


@app.get("/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Health check failed")
        raise HTTPException(503, "Database connection failed.")
    return {"status": "healthy", "database": "connected",
            "ai_configured": bool(GEMINI_API_KEY), "ai_model": GEMINI_MODEL}


@app.post("/report-bug")
def report_bug(title: str = Form(...), description: str = Form(...),
               screenshot: UploadFile = File(None), db: Session = Depends(get_db)):
    if not title.strip() or not description.strip():
        raise HTTPException(400, "Title and description are required.")

    saved = None
    if screenshot and screenshot.filename:
        extension = Path(screenshot.filename).suffix.lower()
        if extension not in MIME_TYPES:
            raise HTTPException(400, "Only PNG, JPG, JPEG and WEBP screenshots are allowed.")
        data = screenshot.file.read(MAX_IMAGE_BYTES + 1)
        if len(data) > MAX_IMAGE_BYTES:
            raise HTTPException(413, "Screenshot must be 5 MB or smaller.")
        filename = f"{uuid.uuid4().hex}{extension}"
        (UPLOAD_DIR / filename).write_bytes(data)
        saved = f"uploads/{filename}"

    bug = Bug(title=title.strip(), description=description.strip(),
              screenshot=saved, status="Waiting")
    db.add(bug)
    db.commit()
    db.refresh(bug)
    return {"message": "Bug reported successfully", "bug": bug_data(bug)}


@app.get("/bugs")
def get_bugs(db: Session = Depends(get_db)):
    return [bug_data(b) for b in db.query(Bug).order_by(Bug.id.desc()).all()]


@app.get("/bugs/{bug_id}/screenshot")
def get_screenshot(bug_id: int, db: Session = Depends(get_db)):
    path = screenshot_path(find_or_404(db, Bug, bug_id, "Bug"))
    if not path:
        raise HTTPException(404, "Screenshot not found.")
    return FileResponse(path)


@app.post("/analyze-bug/{bug_id}")
def analyze_bug(bug_id: int, db: Session = Depends(get_db)):
    bug = find_or_404(db, Bug, bug_id, "Bug")
    prompt = f"""You are an expert software testing engineer.
Analyze this bug. If a screenshot is attached, pay close attention to the
annotations (circles, arrows, boxes, notes) that mark the problem.

Title: {bug.title}
Description: {bug.description}

Return ONLY valid JSON:
{{"severity": "Critical, High, Medium or Low",
  "root_cause": "Likely technical reason",
  "suggested_solution": "Recommended solution",
  "code_fix": {{"language": "", "original_code": "", "fixed_code": ""}},
  "steps": ["Fix step 1", "Fix step 2"],
  "prevention": "How to prevent it"}}

You cannot see the source code unless it is given above. Do not invent it:
use null for code_fix when you cannot write a reliable fix."""

    contents = [prompt]
    path = screenshot_path(bug)
    if path:
        contents.append(types.Part.from_bytes(
            data=path.read_bytes(), mime_type=MIME_TYPES[path.suffix.lower()]))

    result = generate_ai_json(contents)
    bug.ai_analysis = json.dumps(result)
    bug.status = "Analyzed"
    db.commit()
    return {"message": "Bug analyzed successfully", "bug_id": bug.id, "analysis": result}


@app.post("/scan-code")
def scan_code(code: str = Form(...), language: str = Form("python"),
              db: Session = Depends(get_db)):
    if not code.strip():
        raise HTTPException(400, "Please provide code to scan.")
    if len(code) > 30000:
        raise HTTPException(413, "Code is too large. Maximum is 30000 characters.")

    prompt = f"""You are a senior code reviewer and security analyst.
Review this {language} code for syntax, runtime, logic, security,
performance, edge-case and quality problems. Report only genuine issues and
preserve the original functionality.

CODE:
{code}

Return ONLY valid JSON:
{{"overall_status": "Passed or Issues Found", "total_issues": 0,
  "severity": "None, Low, Medium, High or Critical",
  "issues": [{{"title": "", "severity": "", "line_hint": "line number or function",
               "description": "", "suggestion": ""}}],
  "corrected_code": "Complete corrected code",
  "summary": "Overall review"}}"""

    result = generate_ai_json(prompt)
    if not isinstance(result.get("issues"), list) or "summary" not in result:
        raise HTTPException(502, "AI returned an incomplete scan result.")

    result["total_issues"] = len(result["issues"])
    result["overall_status"] = "Issues Found" if result["issues"] else "Passed"
    if not result["issues"]:
        result["severity"] = "None"

    scan = CodeScan(language=language, code=code, scan_result=json.dumps(result),
                    created_at=datetime.now(timezone.utc).isoformat())
    db.add(scan)
    db.commit()
    db.refresh(scan)
    return {"message": "Code scan completed successfully",
            "scan_id": scan.id, "result": result}


@app.get("/scan-history")
def get_scan_history(db: Session = Depends(get_db)):
    return [scan_data(s) for s in db.query(CodeScan).order_by(CodeScan.id.desc()).all()]


@app.get("/scan-history/{scan_id}")
def get_single_scan(scan_id: int, db: Session = Depends(get_db)):
    return scan_data(find_or_404(db, CodeScan, scan_id, "Scan"))


@app.delete("/scan-history/{scan_id}")
def delete_scan(scan_id: int, db: Session = Depends(get_db)):
    db.delete(find_or_404(db, CodeScan, scan_id, "Scan"))
    db.commit()
    return {"message": "Scan deleted successfully", "scan_id": scan_id}