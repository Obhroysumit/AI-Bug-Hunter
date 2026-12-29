
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Depends
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from pathlib import Path
from dotenv import load_dotenv
from google import genai
from datetime import datetime
import shutil
import uuid
import os
import json

from database import engine, SessionLocal, Base
from models import Bug, CodeScan

Base.metadata.create_all(bind=engine)

app = FastAPI(title="AI Bug Hunter API")

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

# --------------------------------
# CORS CONFIGURATION
# --------------------------------

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "https://ai-bug-hunter-frontend.onrender.com"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

UPLOAD_DIR = Path(__file__).resolve().parent / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# --------------------------------
# HOME & HEALTH
# --------------------------------

@app.get("/")
def home():
    return {
        "message": "AI Bug Hunter Backend is Running!"
    }


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "agent": "ready",
        "database": "connected"
    }


# --------------------------------
# REPORT BUG
# --------------------------------

@app.post("/report-bug")
async def report_bug(
    title: str = Form(...),
    description: str = Form(...),
    screenshot: UploadFile = File(None),
    db: Session = Depends(get_db)
):
    screenshot_path = None

    if screenshot and screenshot.filename:
        extension = Path(screenshot.filename).suffix.lower()

        if extension not in [".png", ".jpg", ".jpeg", ".webp"]:
            raise HTTPException(
                status_code=400,
                detail="Invalid image format"
            )

        filename = f"{uuid.uuid4()}{extension}"
        file_path = UPLOAD_DIR / filename

        try:
            with file_path.open("wb") as buffer:
                shutil.copyfileobj(screenshot.file, buffer)
        finally:
            await screenshot.close()

        screenshot_path = str(file_path)

    new_bug = Bug(
        title=title,
        description=description,
        screenshot=screenshot_path,
        status="Waiting",
        ai_analysis=None
    )

    try:
        db.add(new_bug)
        db.commit()
        db.refresh(new_bug)

        return {
            "message": "Bug reported successfully!",
            "bug": {
                "id": new_bug.id,
                "title": new_bug.title,
                "description": new_bug.description,
                "screenshot": new_bug.screenshot,
                "status": new_bug.status,
                "ai_analysis": new_bug.ai_analysis
            }
        }

    except Exception as e:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail=f"Database error: {str(e)}"
        )


# --------------------------------
# GET ALL BUGS
# --------------------------------

@app.get("/bugs")
def get_bugs(db: Session = Depends(get_db)):

    all_bugs = db.query(Bug).order_by(Bug.id.asc()).all()

    return [
        {
            "id": bug.id,
            "title": bug.title,
            "description": bug.description,
            "screenshot": bug.screenshot,
            "status": bug.status,
            "ai_analysis": bug.ai_analysis
        }
        for bug in all_bugs
    ]


# --------------------------------
# ANALYZE BUG WITH GEMINI
# --------------------------------

@app.post("/analyze-bug/{bug_id}")
def analyze_bug(
    bug_id: int,
    db: Session = Depends(get_db)
):

    bug = db.query(Bug).filter(Bug.id == bug_id).first()

    if bug is None:
        raise HTTPException(
            status_code=404,
            detail="Bug not found"
        )

    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        raise HTTPException(
            status_code=500,
            detail="Gemini API key not found"
        )

    try:
        client = genai.Client(api_key=api_key)

        prompt = f"""
You are an expert software debugging AI agent.

Analyze this software bug carefully.

Bug Title: {bug.title}
Bug Description: {bug.description}

Return ONLY valid JSON:

{{
  "root_cause": "Explain the possible root cause.",
  "severity": "Low, Medium, High, or Critical",
  "suggested_solution": "Explain the solution.",
  "code_fix": {{
    "language": "Programming language",
    "original_code": "Original code if provided, otherwise Not Provided",
    "fixed_code": "Illustrative corrected code."
  }},
  "steps": [
    "Step 1",
    "Step 2",
    "Step 3"
  ],
  "prevention": "Explain how to prevent this bug."
}}

Important:
- Do not invent original source code.
- Clearly label illustrative code.
- Never claim code was actually modified or tested.
- Explain uncertainty when information is insufficient.
- Severity must be Low, Medium, High, or Critical.
"""

        response = client.models.generate_content(
            model="gemini-3.5-flash",
            contents=prompt,
            config={
                "response_mime_type": "application/json"
            }
        )

        if not response.text:
            raise ValueError("Gemini returned an empty response")

        result = json.loads(response.text)

        required_fields = [
            "root_cause",
            "severity",
            "suggested_solution",
            "code_fix",
            "steps",
            "prevention"
        ]

        for field in required_fields:
            if field not in result:
                raise ValueError(
                    f"Missing AI response field: {field}"
                )

        if result["severity"] not in [
            "Low", "Medium", "High", "Critical"
        ]:
            result["severity"] = "Medium"

        bug.ai_analysis = json.dumps(result)
        bug.status = "Analyzed"

        db.commit()
        db.refresh(bug)

        return {
            "message": "AI analysis generated successfully!",
            "bug_id": bug_id,
            "analysis": result
        }

    except Exception as e:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail=f"AI analysis failed: {str(e)}"
        )


# --------------------------------
# SCAN CODE WITH GEMINI
# --------------------------------

@app.post("/scan-code")
def scan_code(
    code: str = Form(...),
    language: str = Form("Python"),
    db: Session = Depends(get_db)
):

    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        raise HTTPException(
            status_code=500,
            detail="Gemini API key not found"
        )

    if not code.strip():
        raise HTTPException(
            status_code=400,
            detail="Please provide code to scan"
        )

    try:
        client = genai.Client(api_key=api_key)

        prompt = f"""
You are an expert AI Code Reviewer.

Analyze the following {language} code.

CODE:
{code}

Return ONLY valid JSON:

{{
    "overall_status": "Clean or Issues Found",
    "total_issues": 0,
    "severity": "Low, Medium, High, or Critical",
    "issues": [
        {{
            "title": "Issue title",
            "description": "Explain the issue",
            "line_hint": "Approximate line or code section",
            "suggestion": "How to fix it"
        }}
    ],
    "corrected_code": "Provide corrected code",
    "summary": "Short analysis summary"
}}

Do not invent issues. If no issue exists, return an empty issues array.
"""

        response = client.models.generate_content(
            model="gemini-3.5-flash",
            contents=prompt,
            config={
                "response_mime_type": "application/json"
            }
        )

        if not response.text:
            raise ValueError("Empty AI response")

        result = json.loads(response.text)

        new_scan = CodeScan(
            language=language,
            code=code,
            scan_result=json.dumps(result),
            created_at=datetime.now().isoformat()
        )

        db.add(new_scan)
        db.commit()
        db.refresh(new_scan)

        return {
            "message": "Code scan completed and saved!",
            "scan_id": new_scan.id,
            "result": result
        }

    except Exception as e:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail=f"Code scanning failed: {str(e)}"
        )


# --------------------------------
# GET CODE SCAN HISTORY
# --------------------------------

@app.get("/scan-history")
def get_scan_history(
    db: Session = Depends(get_db)
):

    scans = (
        db.query(CodeScan)
        .order_by(CodeScan.id.desc())
        .all()
    )

    return [
        {
            "id": scan.id,
            "language": scan.language,
            "code": scan.code,
            "result": json.loads(scan.scan_result),
            "created_at": scan.created_at
        }
        for scan in scans
    ]


# --------------------------------
# GET SINGLE SCAN
# --------------------------------

@app.get("/scan-history/{scan_id}")
def get_single_scan(
    scan_id: int,
    db: Session = Depends(get_db)
):

    scan = (
        db.query(CodeScan)
        .filter(CodeScan.id == scan_id)
        .first()
    )

    if scan is None:
        raise HTTPException(
            status_code=404,
            detail="Scan history not found"
        )

    return {
        "id": scan.id,
        "language": scan.language,
        "code": scan.code,
        "result": json.loads(scan.scan_result),
        "created_at": scan.created_at
    }


# --------------------------------
# DELETE SINGLE SCAN
# --------------------------------

@app.delete("/scan-history/{scan_id}")
def delete_scan(
    scan_id: int,
    db: Session = Depends(get_db)
):

    scan = (
        db.query(CodeScan)
        .filter(CodeScan.id == scan_id)
        .first()
    )

    if scan is None:
        raise HTTPException(
            status_code=404,
            detail="Scan history not found"
        )

    try:
        db.delete(scan)
        db.commit()

        return {
            "message": "Scan history deleted successfully!",
            "scan_id": scan_id
        }

    except Exception as e:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail=f"Delete failed: {str(e)}"
        )
