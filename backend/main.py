
import os
import json
import time
import uuid
import shutil
import logging
import re

from pathlib import Path
from datetime import datetime, timezone

from dotenv import load_dotenv
from fastapi import (
    FastAPI,
    UploadFile,
    File,
    Form,
    HTTPException,
    Depends
)
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session
from google import genai
from google.genai import errors

from database import engine, SessionLocal, Base
from models import Bug, CodeScan


# =========================================================
# CONFIGURATION
# =========================================================

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash")

MAX_RETRIES = 3
RETRYABLE_STATUS_CODES = {408, 500, 502, 503, 504}

UPLOAD_DIR = Path(__file__).resolve().parent / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="AI Bug Hunter API",
    version="3.0.0"
)


# =========================================================
# CORS
# =========================================================

allowed_origins = [
    "http://localhost:5173",
    "https://ai-bug-hunter-frontend.onrender.com"
]

extra_origins = os.getenv("CORS_ORIGINS", "")

if extra_origins:
    allowed_origins.extend(
        origin.strip()
        for origin in extra_origins.split(",")
        if origin.strip()
    )

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(set(allowed_origins)),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# =========================================================
# DATABASE
# =========================================================

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# =========================================================
# GEMINI JSON RESPONSE HELPER
# =========================================================

def clean_json_response(response_text: str):
    if not response_text:
        raise ValueError("Empty AI response")

    text = response_text.strip()

    # Remove Markdown code fences if Gemini returns them
    text = re.sub(
        r"^```(?:json)?\s*",
        "",
        text,
        flags=re.IGNORECASE
    )

    text = re.sub(r"\s*```$", "", text)

    result = json.loads(text)

    if not isinstance(result, dict):
        raise ValueError("AI response is not a JSON object")

    return result


def generate_ai_json(prompt: str):

    if not GEMINI_API_KEY:
        raise HTTPException(
            status_code=500,
            detail="Gemini API key is missing. Configure GEMINI_API_KEY in Render."
        )

    try:
        client = genai.Client(api_key=GEMINI_API_KEY)
    except Exception:
        logger.exception("Unable to initialize Gemini client")

        raise HTTPException(
            status_code=500,
            detail="Unable to initialize Gemini. Check API configuration."
        )

    for attempt in range(MAX_RETRIES):

        try:
            logger.info(
                "Gemini request attempt %s/%s using model %s",
                attempt + 1,
                MAX_RETRIES,
                GEMINI_MODEL
            )

            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config={
                    "response_mime_type": "application/json"
                }
            )

            result = clean_json_response(response.text)

            logger.info("Gemini request successful")

            return result

        except errors.APIError as e:

            status_code = getattr(e, "code", None)

            try:
                status_code = int(status_code)
            except (TypeError, ValueError):
                status_code = None

            logger.error(
                "Gemini API error. Status: %s. Error: %s",
                status_code,
                str(e)
            )

            # Do not hide quota errors behind a 503
            if status_code == 429:
                raise HTTPException(
                    status_code=429,
                    detail=(
                        "Gemini API quota or rate limit exceeded. "
                        "Check your Google AI Studio API usage, "
                        "quota and billing limits."
                    )
                )

            # Retry temporary server errors
            if status_code in RETRYABLE_STATUS_CODES:

                if attempt < MAX_RETRIES - 1:
                    wait_time = 2 ** (attempt + 1)

                    logger.warning(
                        "Gemini temporarily unavailable. "
                        "Retrying after %s seconds.",
                        wait_time
                    )

                    time.sleep(wait_time)
                    continue

                raise HTTPException(
                    status_code=503,
                    detail=(
                        "Gemini AI service is temporarily unavailable "
                        "after multiple attempts. Please try again later."
                    )
                )

            raise HTTPException(
                status_code=502,
                detail=(
                    "Gemini API request failed. Check the API key, "
                    "model name and API permissions."
                )
            )

        except json.JSONDecodeError:
            logger.exception("Gemini returned invalid JSON")

            raise HTTPException(
                status_code=502,
                detail="Gemini returned an invalid JSON response."
            )

        except HTTPException:
            raise

        except Exception:
            logger.exception("Unexpected Gemini processing error")

            raise HTTPException(
                status_code=502,
                detail="Unable to process the Gemini AI response."
            )

    raise HTTPException(
        status_code=503,
        detail="Gemini AI service is temporarily unavailable."
    )


# =========================================================
# HEALTH CHECK
# =========================================================

@app.get("/")
def home():
    return {
        "message": "AI Bug Hunter API is running",
        "version": "3.0.0"
    }


@app.get("/health")
def health(db: Session = Depends(get_db)):

    try:
        db.execute(__import__("sqlalchemy").text("SELECT 1"))

        return {
            "status": "healthy",
            "database": "connected",
            "ai_configured": bool(GEMINI_API_KEY),
            "ai_model": GEMINI_MODEL
        }

    except Exception:
        logger.exception("Health check failed")

        raise HTTPException(
            status_code=503,
            detail="Database connection failed."
        )


# =========================================================
# REPORT BUG
# =========================================================

@app.post("/report-bug")
async def report_bug(
    title: str = Form(...),
    description: str = Form(...),
    screenshot: UploadFile = File(None),
    db: Session = Depends(get_db)
):

    saved_screenshot = None

    try:
        if not title.strip() or not description.strip():
            raise HTTPException(
                status_code=400,
                detail="Title and description are required."
            )

        if screenshot and screenshot.filename:

            extension = Path(screenshot.filename).suffix.lower()

            allowed_extensions = {
                ".png", ".jpg", ".jpeg", ".webp"
            }

            if extension not in allowed_extensions:
                raise HTTPException(
                    status_code=400,
                    detail="Only PNG, JPG, JPEG and WEBP screenshots are allowed."
                )

            filename = f"{uuid.uuid4().hex}{extension}"
            file_path = UPLOAD_DIR / filename

            with file_path.open("wb") as buffer:
                shutil.copyfileobj(screenshot.file, buffer)

            saved_screenshot = f"uploads/{filename}"

        bug = Bug(
            title=title.strip(),
            description=description.strip(),
            screenshot=saved_screenshot,
            status="Waiting"
        )

        db.add(bug)
        db.commit()
        db.refresh(bug)

        return {
            "message": "Bug reported successfully",
            "bug": {
                "id": bug.id,
                "title": bug.title,
                "description": bug.description,
                "screenshot": bug.screenshot,
                "status": bug.status,
                "ai_analysis": bug.ai_analysis
            }
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        logger.exception("Bug reporting failed")

        raise HTTPException(
            status_code=500,
            detail="Unable to report bug."
        )


# =========================================================
# GET ALL BUGS
# =========================================================

@app.get("/bugs")
def get_bugs(db: Session = Depends(get_db)):

    try:
        bugs = db.query(Bug).order_by(Bug.id.desc()).all()

        return [
            {
                "id": bug.id,
                "title": bug.title,
                "description": bug.description,
                "screenshot": bug.screenshot,
                "status": bug.status,
                "ai_analysis": bug.ai_analysis
            }
            for bug in bugs
        ]

    except Exception:
        logger.exception("Unable to fetch bugs")

        raise HTTPException(
            status_code=500,
            detail="Unable to fetch bugs."
        )


# =========================================================
# AI BUG ANALYSIS
# =========================================================

@app.post("/analyze-bug/{bug_id}")
def analyze_bug(
    bug_id: int,
    db: Session = Depends(get_db)
):

    bug = db.query(Bug).filter(Bug.id == bug_id).first()

    if not bug:
        raise HTTPException(
            status_code=404,
            detail="Bug not found."
        )

    prompt = f"""
You are an expert software testing engineer.

Analyze the following software bug carefully.

Bug title:
{bug.title}

Bug description:
{bug.description}

Return ONLY valid JSON with these keys:

{{
    "summary": "Short explanation of the bug",
    "severity": "Critical, High, Medium or Low",
    "root_cause": "Possible technical reason",
    "steps_to_reproduce": ["Step 1", "Step 2"],
    "suggested_fix": "Detailed recommended solution",
    "recommendations": ["Recommendation 1", "Recommendation 2"]
}}

Do not invent information that is not supported by the report.
If information is missing, clearly mention that.
"""

    try:
        result = generate_ai_json(prompt)

        bug.ai_analysis = json.dumps(result)
        bug.status = "Analyzed"

        db.commit()
        db.refresh(bug)

        return {
            "message": "Bug analyzed successfully",
            "bug_id": bug.id,
            "analysis": result
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        logger.exception("Bug analysis failed")

        raise HTTPException(
            status_code=500,
            detail="Unable to analyze bug."
        )


# =========================================================
# CODE SCANNER
# =========================================================

@app.post("/scan-code")
def scan_code(
    code: str = Form(...),
    language: str = Form("python"),
    db: Session = Depends(get_db)
):

    if not code.strip():
        raise HTTPException(
            status_code=400,
            detail="Please provide code to scan."
        )

    if len(code) > 30000:
        raise HTTPException(
            status_code=413,
            detail="Code is too large. Maximum allowed size is 30000 characters."
        )

    prompt = f"""
You are an expert senior software developer,
code reviewer and security analyst.

Review the following {language} code carefully.

CODE:
{code}

Check for:
1. Syntax errors
2. Runtime errors
3. Logical errors
4. Security vulnerabilities
5. Performance issues
6. Bad coding practices
7. Edge cases
8. Code quality

IMPORTANT:
- Do not report imaginary errors.
- Correct code should be identified as having no issues.
- Only report genuine problems.
- Give practical explanations.
- Provide corrected code.
- Preserve the original functionality.

Return ONLY valid JSON in this exact structure:

{{
    "overall_status": "Passed or Issues Found",
    "total_issues": 0,
    "severity": "None, Low, Medium, High or Critical",
    "issues": [
        {{
            "type": "Bug, Security, Performance or Code Quality",
            "severity": "Low, Medium, High or Critical",
            "line": 1,
            "title": "Issue title",
            "description": "Explanation of the issue",
            "suggestion": "How to fix it"
        }}
    ],
    "corrected_code": "Complete corrected code",
    "summary": "Overall code review summary"
}}

If the code has no issues:
- total_issues must be 0
- issues must be an empty array
- severity must be None
- overall_status must be Passed
- corrected_code must preserve the original code.
"""

    try:
        result = generate_ai_json(prompt)

        required_fields = [
            "overall_status",
            "total_issues",
            "severity",
            "issues",
            "corrected_code",
            "summary"
        ]

        missing_fields = [
            field for field in required_fields
            if field not in result
        ]

        if missing_fields:
            raise HTTPException(
                status_code=502,
                detail="AI response is missing required scan result fields."
            )

        if not isinstance(result["issues"], list):
            raise HTTPException(
                status_code=502,
                detail="AI returned an invalid issues list."
            )

        result["total_issues"] = len(result["issues"])

        if result["total_issues"] == 0:
            result["overall_status"] = "Passed"
            result["severity"] = "None"
        else:
            result["overall_status"] = "Issues Found"

        scan = CodeScan(
            language=language,
            code=code,
            scan_result=json.dumps(result),
            created_at=datetime.now(timezone.utc).isoformat()
        )

        db.add(scan)
        db.commit()
        db.refresh(scan)

        return {
            "message": "Code scan completed successfully",
            "scan_id": scan.id,
            **result
        }

    except HTTPException:
        db.rollback()
        raise

    except Exception:
        db.rollback()
        logger.exception("Code scanning failed")

        raise HTTPException(
            status_code=500,
            detail="Code scanning failed due to an internal server error."
        )


# =========================================================
# SCAN HISTORY
# =========================================================

@app.get("/scan-history")
def get_scan_history(db: Session = Depends(get_db)):

    try:
        scans = (
            db.query(CodeScan)
            .order_by(CodeScan.id.desc())
            .all()
        )

        history = []

        for scan in scans:

            try:
                result = json.loads(scan.scan_result)
            except (json.JSONDecodeError, TypeError):
                result = {}

            history.append({
                "id": scan.id,
                "language": scan.language,
                "code": scan.code,
                "scan_result": result,
                "created_at": scan.created_at
            })

        return history

    except Exception:
        logger.exception("Unable to fetch scan history")

        raise HTTPException(
            status_code=500,
            detail="Unable to fetch scan history."
        )


# =========================================================
# GET SINGLE SCAN
# =========================================================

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

    if not scan:
        raise HTTPException(
            status_code=404,
            detail="Scan not found."
        )

    try:
        result = json.loads(scan.scan_result)
    except (json.JSONDecodeError, TypeError):
        result = {}

    return {
        "id": scan.id,
        "language": scan.language,
        "code": scan.code,
        "scan_result": result,
        "created_at": scan.created_at
    }


# =========================================================
# DELETE SINGLE SCAN
# =========================================================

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

    if not scan:
        raise HTTPException(
            status_code=404,
            detail="Scan not found."
        )

    try:
        db.delete(scan)
        db.commit()

        return {
            "message": "Scan deleted successfully",
            "scan_id": scan_id
        }

    except Exception:
        db.rollback()
        logger.exception("Unable to delete scan")

        raise HTTPException(
            status_code=500,
            detail="Unable to delete scan."
        )
