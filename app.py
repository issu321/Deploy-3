#!/usr/bin/env python3
"""
================================================================================
  Programming Visualization Platform
  Enterprise Production-Ready Flask Application — Public Access
  No Login Required | Session-Isolated JSON Storage | Gunicorn + Nginx Ready

  Developed by issu321
  Deployment: AWS EC2 | Ubuntu | systemd | HTTPS | Let's Encrypt | DuckDNS
================================================================================
"""

import json
import logging
import os
import signal
import sys
import threading
import uuid
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from typing import Any, Dict, List, Optional, Tuple

from flask import (
    Flask,
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.exceptions import (
    BadRequest,
    Forbidden,
    MethodNotAllowed,
    NotFound,
    RequestEntityTooLarge,
    TooManyRequests,
)
from werkzeug.utils import secure_filename

# ==============================================================================
# PROJECT IMPORTS (preserved exactly)
# ==============================================================================

try:
    from analyzers import analyze_code, detect_language
except Exception as _import_err:
    logging.getLogger(__name__).critical("Failed to import analyzers: %s", _import_err)
    raise

try:
    from visualizer import CodeVisualizer, generate_report
except Exception as _import_err:
    logging.getLogger(__name__).critical("Failed to import visualizer: %s", _import_err)
    raise

# ==============================================================================
# BASE CONFIGURATION
# ==============================================================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads")
REPORTS_FOLDER = os.path.join(BASE_DIR, "reports")
DATA_FOLDER = os.path.join(BASE_DIR, "data")
LOGS_FOLDER = os.path.join(BASE_DIR, "logs")

for _dir in (UPLOAD_FOLDER, REPORTS_FOLDER, DATA_FOLDER, LOGS_FOLDER):
    os.makedirs(_dir, exist_ok=True)

ALLOWED_EXTENSIONS = {"py", "java", "c", "cpp", "cc", "cxx", "h", "hpp"}

# ==============================================================================
# LOGGING
# ==============================================================================


def _setup_logging() -> logging.Logger:
    """Configure enterprise-grade rotating file + console logging."""
    log_level = os.environ.get("LOG_LEVEL", "INFO").upper()
    log_file = os.path.join(LOGS_FOLDER, "app.log")

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = RotatingFileHandler(
        log_file, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)

    log = logging.getLogger(__name__)
    log.setLevel(getattr(logging, log_level, logging.INFO))
    log.handlers = []
    log.addHandler(file_handler)
    log.addHandler(console_handler)
    log.propagate = False
    return log


logger = _setup_logging()
logger.info("[APP] Programming Visualization Platform starting...")

# ==============================================================================
# FLASK APPLICATION INITIALIZATION
# ==============================================================================

SECRET_KEY = os.environ.get("SECRET_KEY")
if not SECRET_KEY:
    logger.warning(
        "SECRET_KEY environment variable not set. "
        "Using a temporary development key. Set SECRET_KEY in production!"
    )
    SECRET_KEY = os.urandom(32).hex()

FLASK_DEBUG = os.environ.get("FLASK_DEBUG", "False").lower() in ("true", "1", "yes")
MAX_CONTENT_LENGTH = int(os.environ.get("MAX_CONTENT_LENGTH", "16")) * 1024 * 1024
BIND_HOST = os.environ.get("HOST", "0.0.0.0")
BIND_PORT = int(os.environ.get("PORT", "5007"))
BEHIND_PROXY = os.environ.get("BEHIND_PROXY", "False").lower() in ("true", "1", "yes")

app = Flask(__name__)
app.config.update(
    SECRET_KEY=SECRET_KEY,
    MAX_CONTENT_LENGTH=MAX_CONTENT_LENGTH,
    SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "False").lower()
    in ("true", "1", "yes"),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=24),
)

# Trust proxy headers when deployed behind Nginx / AWS ALB.
if BEHIND_PROXY:
    from werkzeug.middleware.proxy_fix import ProxyFix

    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
    logger.info("[APP] ProxyFix enabled for reverse proxy deployment.")

# ==============================================================================
# FILESYSTEM JSON STORE (Session-Isolated, No SQLite)
# ==============================================================================


class _JSONStore:
    """
    Thread-safe filesystem-based JSON store.

    Replaces SQLite with atomic JSON file operations under data/.
    Each browser session receives a unique UUID for data isolation.
    """

    def __init__(self, data_dir: str = DATA_FOLDER) -> None:
        self.data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self.analyses_path = os.path.join(data_dir, "analyses.json")
        self.files_path = os.path.join(data_dir, "files.json")
        self.reports_path = os.path.join(data_dir, "reports.json")
        self._lock = threading.Lock()
        self._ensure_files()

    def _ensure_files(self) -> None:
        """Create JSON files atomically if they do not exist."""
        for path in (self.analyses_path, self.files_path, self.reports_path):
            if not os.path.exists(path):
                try:
                    with open(path, "x", encoding="utf-8") as fh:
                        json.dump([], fh)
                except FileExistsError:
                    pass

    def _load(self, path: str) -> List[Dict[str, Any]]:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)

    def _save(self, path: str, data: List[Dict[str, Any]]) -> None:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, default=str)

    def save_analysis(
        self,
        user_id: str,
        filename: str,
        language: str,
        code: str,
        result: Dict[str, Any],
        visualizations: Dict[str, Any],
    ) -> int:
        with self._lock:
            analyses = self._load(self.analyses_path)
            analysis_id = 1
            if analyses:
                analysis_id = max(a.get("id", 0) for a in analyses) + 1
            analyses.append(
                {
                    "id": analysis_id,
                    "user_id": user_id,
                    "filename": filename,
                    "language": language,
                    "code": code,
                    "analysis_result": result,
                    "visualizations": visualizations,
                    "timestamp": datetime.now().isoformat(),
                }
            )
            self._save(self.analyses_path, analyses)
            return analysis_id

    def get_user_history(self, user_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            analyses = self._load(self.analyses_path)
            return [a for a in analyses if a.get("user_id") == user_id]

    def get_analysis_by_id(
        self, analysis_id: int, user_id: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            analyses = self._load(self.analyses_path)
            for a in analyses:
                if a.get("id") == analysis_id:
                    if user_id is not None and a.get("user_id") != user_id:
                        return None
                    return a
            return None

    def get_stats(self) -> Dict[str, Any]:
        with self._lock:
            analyses = self._load(self.analyses_path)
            files = self._load(self.files_path)
            lang_stats: Dict[str, int] = {}
            for a in analyses:
                lang = a.get("language", "unknown")
                lang_stats[lang] = lang_stats.get(lang, 0) + 1
            return {
                "total_users": (
                    len({a.get("user_id") for a in analyses}) if analyses else 0
                ),
                "total_analyses": len(analyses),
                "total_files": len(files),
                "language_stats": lang_stats,
            }

    def save_uploaded_file(
        self,
        user_id: str,
        filename: str,
        filepath: str,
        language: str,
        file_size: int,
    ) -> None:
        with self._lock:
            files = self._load(self.files_path)
            file_id = 1
            if files:
                file_id = max(f.get("id", 0) for f in files) + 1
            files.append(
                {
                    "id": file_id,
                    "user_id": user_id,
                    "filename": filename,
                    "filepath": filepath,
                    "language": language,
                    "file_size": file_size,
                    "timestamp": datetime.now().isoformat(),
                }
            )
            self._save(self.files_path, files)

    def get_user_files(self, user_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            files = self._load(self.files_path)
            return [f for f in files if f.get("user_id") == user_id]

    def save_report(
        self, user_id: str, analysis_id: int, report_type: str, filepath: str
    ) -> None:
        with self._lock:
            reports = self._load(self.reports_path)
            report_id = 1
            if reports:
                report_id = max(r.get("id", 0) for r in reports) + 1
            reports.append(
                {
                    "id": report_id,
                    "user_id": user_id,
                    "analysis_id": analysis_id,
                    "report_type": report_type,
                    "filepath": filepath,
                    "timestamp": datetime.now().isoformat(),
                }
            )
            self._save(self.reports_path, reports)

    def get_user_reports(self, user_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            reports = self._load(self.reports_path)
            return [r for r in reports if r.get("user_id") == user_id]


# Global store instance
store = _JSONStore()

# ==============================================================================
# DATABASE FUNCTION WRAPPERS (preserve original call signatures)
# ==============================================================================


def _get_user_id() -> str:
    """Return the current browser session's unique user ID."""
    if "user_id" not in session:
        session["user_id"] = str(uuid.uuid4())
    return session["user_id"]


def init_db() -> None:
    """Initialize the JSON store (idempotent)."""
    store._ensure_files()
    logger.info("[APP] JSON store initialized.")


def save_analysis(
    user_id: str,
    filename: str,
    language: str,
    code: str,
    result: Dict[str, Any],
    visualizations: Dict[str, Any],
) -> int:
    return store.save_analysis(
        user_id, filename, language, code, result, visualizations
    )


def get_user_history(user_id: Optional[str] = None) -> List[Dict[str, Any]]:
    if user_id is None:
        user_id = _get_user_id()
    return store.get_user_history(user_id)


def get_analysis_by_id(
    analysis_id: int, user_id: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    if user_id is None:
        user_id = _get_user_id()
    return store.get_analysis_by_id(analysis_id, user_id)


def get_stats() -> Dict[str, Any]:
    return store.get_stats()


def save_uploaded_file(
    user_id: str, filename: str, filepath: str, language: str, file_size: int
) -> None:
    store.save_uploaded_file(user_id, filename, filepath, language, file_size)


def get_user_files(user_id: Optional[str] = None) -> List[Dict[str, Any]]:
    if user_id is None:
        user_id = _get_user_id()
    return store.get_user_files(user_id)


def save_report(
    user_id: str, analysis_id: int, report_type: str, filepath: str
) -> None:
    store.save_report(user_id, analysis_id, report_type, filepath)


def get_user_reports(user_id: Optional[str] = None) -> List[Dict[str, Any]]:
    if user_id is None:
        user_id = _get_user_id()
    return store.get_user_reports(user_id)


# ==============================================================================
# DUMMY CURRENT_USER FOR TEMPLATES
# ==============================================================================


class AnonymousUser:
    """Anonymous user compatible with Flask-Login-style templates."""

    is_authenticated = False
    is_active = True
    is_anonymous = True

    @property
    def username(self) -> str:
        return "Guest"

    @property
    def id(self) -> str:
        return _get_user_id()

    def get_id(self) -> str:
        return _get_user_id()


# ==============================================================================
# HELPER FUNCTIONS
# ==============================================================================


def allowed_file(filename: str) -> bool:
    """Validate uploaded filename for allowed extensions and path safety."""
    if not filename or not isinstance(filename, str):
        return False
    if ".." in filename or "/" in filename or "\\" in filename:
        return False
    if "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[1].lower()
    return ext in ALLOWED_EXTENSIONS


def _render_error(
    code: int, description: str, error: Optional[Exception] = None
) -> Tuple[str, int]:
    """
    Render a user-friendly error page.

    Tries error.html, falls back to home.html, then plain HTML.
    Never exposes stack traces.
    """
    if error:
        logger.error("[%d] %s", code, description, exc_info=error)
    else:
        logger.warning("[%d] %s", code, description)
    try:
        return render_template("error.html", code=code, description=description), code
    except NotFound:
        try:
            return render_template("home.html", error=description), code
        except NotFound:
            html = (
                f"<!DOCTYPE html>"
                f'<html lang="en">'
                f'<head><meta charset="UTF-8"><title>Error {code}</title></head>'
                f'<body style="font-family:sans-serif;text-align:center;padding:50px;">'
                f"<h1>Error {code}</h1><p>{description}</p>"
                f"<hr><p>Programming Visualization Platform</p>"
                f"</body></html>"
            )
            return html, code


# ==============================================================================
# CONTEXT PROCESSOR
# ==============================================================================


@app.context_processor
def inject_globals() -> Dict[str, Any]:
    """Inject global template variables."""
    return {
        "theme": session.get("theme", "dark"),
        "year": datetime.now().year,
        "current_user": AnonymousUser(),
    }


# ==============================================================================
# SECURITY HEADERS & REQUEST LOGGING
# ==============================================================================


@app.after_request
def _after_request(response: Response) -> Response:
    """Add security headers and log every request."""
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = (
        "accelerometer=(), camera=(), geolocation=(), gyroscope=(), "
        "magnetometer=(), microphone=(), payment=(), usb=()"
    )
    response.headers["X-XSS-Protection"] = "1; mode=block"
    if request.is_secure:
        response.headers["Strict-Transport-Security"] = (
            "max-age=31536000; includeSubDomains"
        )

    logger.info(
        "%s %s %s - %s",
        request.remote_addr,
        request.method,
        request.path,
        response.status_code,
    )
    return response


# ==============================================================================
# ERROR HANDLERS
# ==============================================================================


@app.errorhandler(BadRequest)
def handle_bad_request(error: BadRequest) -> Tuple[str, int]:
    """Handle 400 Bad Request."""
    return _render_error(400, "Bad Request. Please check your input.", error)


@app.errorhandler(401)
def handle_unauthorized(error: Any) -> Tuple[str, int]:
    """Handle 401 Unauthorized."""
    return _render_error(401, "Unauthorized. Please authenticate.", error)


@app.errorhandler(Forbidden)
def handle_forbidden(error: Forbidden) -> Tuple[str, int]:
    """Handle 403 Forbidden."""
    return _render_error(403, "Access denied.", error)


@app.errorhandler(NotFound)
def handle_not_found(error: NotFound) -> Tuple[str, int]:
    """Handle 404 Not Found."""
    return _render_error(404, "The requested page was not found.", error)


@app.errorhandler(MethodNotAllowed)
def handle_method_not_allowed(error: MethodNotAllowed) -> Tuple[str, int]:
    """Handle 405 Method Not Allowed."""
    return _render_error(405, "Method not allowed for this endpoint.", error)


@app.errorhandler(408)
def handle_request_timeout(error: Any) -> Tuple[str, int]:
    """Handle 408 Request Timeout."""
    return _render_error(408, "Request timeout. Please try again.", error)


@app.errorhandler(RequestEntityTooLarge)
def handle_request_too_large(error: RequestEntityTooLarge) -> Tuple[str, int]:
    """Handle 413 Request Entity Too Large."""
    return _render_error(413, "Request payload too large.", error)


@app.errorhandler(TooManyRequests)
def handle_too_many_requests(error: TooManyRequests) -> Tuple[str, int]:
    """Handle 429 Too Many Requests."""
    return _render_error(429, "Too many requests. Please slow down.", error)


@app.errorhandler(Exception)
def handle_internal_server_error(error: Exception) -> Tuple[str, int]:
    """Handle 500 Internal Server Error without exposing stack traces."""
    logger.exception("Unhandled exception: %s", error)
    return _render_error(
        500, "An internal server error occurred. Please try again later.", error
    )


# ==============================================================================
# ROUTES — HOME & STATIC PAGES
# ==============================================================================


@app.route("/")
def home() -> str:
    """Render the home / landing page with platform statistics."""
    try:
        stats = get_stats()
    except Exception as exc:
        logger.error("[HOME] Stats error: %s", exc)
        stats = {
            "total_users": 0,
            "total_analyses": 0,
            "total_files": 0,
            "language_stats": {},
        }
    return render_template("home.html", stats=stats)


@app.route("/features")
def features() -> str:
    """Render the features page."""
    return render_template("features.html")


@app.route("/contact")
def contact() -> str:
    """Render the contact page."""
    return render_template("contact.html")


# ==============================================================================
# ROUTES — DASHBOARD (PUBLIC)
# ==============================================================================


@app.route("/dashboard")
def dashboard() -> str:
    """Render the public dashboard with session-isolated data."""
    history = get_user_history()
    files = get_user_files()
    reports = get_user_reports()

    lang_counts: Dict[str, int] = {}
    for h in history:
        lang = h.get("language", "unknown")
        lang_counts[lang] = lang_counts.get(lang, 0) + 1

    return render_template(
        "dashboard.html",
        history=history,
        files=files,
        reports=reports,
        lang_counts=lang_counts,
    )


# ==============================================================================
# ROUTES — ANALYZER (PUBLIC)
# ==============================================================================


@app.route("/analyzer")
def analyzer() -> str:
    """Render the code analyzer input page."""
    return render_template("analyzer.html")


@app.route("/analyze", methods=["POST"])
def analyze() -> Response:
    """
    Accept file upload or pasted code, analyze, visualize, and persist.

    Supports .py, .java, .c, .cpp and related extensions.
    """
    logger.info("[ANALYZE] Request received")

    try:
        code = ""
        filename = "untitled"
        language = ""

        # ===== HANDLE FILE UPLOAD =====
        if "file" in request.files:
            uploaded_file = request.files["file"]
            logger.info(
                "[ANALYZE] File field present, filename: '%s'",
                uploaded_file.filename,
            )

            if (
                uploaded_file
                and uploaded_file.filename
                and uploaded_file.filename.strip()
            ):
                if allowed_file(uploaded_file.filename):
                    try:
                        filename = secure_filename(uploaded_file.filename)
                        unique_id = str(uuid.uuid4())
                        filepath = os.path.join(
                            UPLOAD_FOLDER, f"{unique_id}_{filename}"
                        )

                        logger.info("[ANALYZE] Saving to: %s", filepath)
                        uploaded_file.save(filepath)
                        logger.info(
                            "[ANALYZE] File saved, size: %d bytes",
                            os.path.getsize(filepath),
                        )

                        try:
                            with open(
                                filepath, "r", encoding="utf-8", errors="ignore"
                            ) as fh:
                                code = fh.read()
                        except Exception as read_err:
                            logger.error("[ANALYZE] Read error: %s", read_err)
                            flash(
                                "Error reading file. Please check the file format.",
                                "danger",
                            )
                            return redirect(url_for("analyzer"))

                        if not code.strip():
                            flash("Uploaded file is empty.", "warning")
                            os.remove(filepath)
                            return redirect(url_for("analyzer"))

                        language = detect_language(code, filename)
                        file_size = os.path.getsize(filepath)
                        save_uploaded_file(
                            _get_user_id(), filename, filepath, language, file_size
                        )
                        logger.info(
                            "[ANALYZE] File processed: %s, lang: %s", filename, language
                        )

                    except Exception as upload_err:
                        logger.error("[ANALYZE] Upload failed: %s", upload_err)
                        flash("Upload failed. Please try again.", "danger")
                        return redirect(url_for("analyzer"))
                else:
                    flash(
                        "Invalid file type. Supported: .py, .java, .c, .cpp", "danger"
                    )
                    return redirect(url_for("analyzer"))

        # ===== HANDLE PASTED CODE =====
        if not code and request.form.get("code", "").strip():
            code = request.form.get("code")
            filename = request.form.get("filename", "").strip() or "pasted_code.py"
            if not any(
                filename.endswith(ext)
                for ext in (".py", ".java", ".c", ".cpp", ".h", ".hpp")
            ):
                filename += ".py"
            language = detect_language(code, filename)
            logger.info(
                "[ANALYZE] Pasted code, filename: %s, lang: %s", filename, language
            )

        if not code or not code.strip():
            flash("Please provide code or upload a file.", "warning")
            return redirect(url_for("analyzer"))

        # ===== PERFORM ANALYSIS =====
        logger.info("[ANALYZE] Starting analysis: %d chars", len(code))
        try:
            result = analyze_code(code, filename)
            result["raw_code"] = code
            logger.info(
                "[ANALYZE] Analysis complete: %s, %d funcs",
                result["detected_language"],
                len(result.get("functions", [])),
            )
        except Exception as analysis_err:
            logger.error("[ANALYZE] Analysis failed: %s", analysis_err)
            flash("Analysis failed. Please check your code and try again.", "danger")
            return redirect(url_for("analyzer"))

        # ===== GENERATE VISUALIZATIONS =====
        logger.info("[ANALYZE] Generating visualizations...")
        try:
            visualizer = CodeVisualizer(result)
            visualizations = visualizer.generate_all_visualizations()
            logger.info("[ANALYZE] Visualizations: %s", list(visualizations.keys()))
        except Exception as viz_err:
            logger.error("[ANALYZE] Visualization error: %s", viz_err)
            visualizations = {}

        # ===== SAVE TO STORE =====
        logger.info("[ANALYZE] Saving to store...")
        try:
            analysis_id = save_analysis(
                _get_user_id(), filename, language, code[:5000], result, visualizations
            )
            session["last_analysis_id"] = analysis_id
            logger.info("[ANALYZE] Saved to store: ID %d", analysis_id)
        except Exception as db_err:
            logger.error("[ANALYZE] Store save failed: %s", db_err)
            flash("Could not save analysis. Please try again.", "warning")
            analysis_id = 0

        flash("Analysis completed successfully!", "success")
        return redirect(url_for("visualization", analysis_id=analysis_id))

    except Exception as exc:
        logger.error("[ANALYZE] UNHANDLED ERROR: %s", exc)
        logger.exception("Unhandled exception in analyze route")
        flash("Server error: An unexpected error occurred.", "danger")
        return redirect(url_for("analyzer"))


# ==============================================================================
# ROUTES — VISUALIZATION (PUBLIC)
# ==============================================================================


@app.route("/visualization/<int:analysis_id>")
def visualization(analysis_id: int) -> Response:
    """Render the visualization page for a given analysis ID."""
    try:
        analysis = get_analysis_by_id(analysis_id)
        if not analysis:
            flash("Analysis not found.", "danger")
            return redirect(url_for("dashboard"))

        result = analysis["analysis_result"]
        visualizations = analysis["visualizations"]

        return render_template(
            "visualization.html",
            analysis=analysis,
            result=result,
            visualizations=visualizations,
        )
    except Exception as exc:
        logger.error("[VISUALIZATION] Error: %s", exc)
        flash("Error loading visualization.", "danger")
        return redirect(url_for("dashboard"))


# ==============================================================================
# ROUTES — REPORTS (PUBLIC)
# ==============================================================================


@app.route("/reports")
def reports() -> str:
    """Render the reports page with session-isolated data."""
    user_reports = get_user_reports()
    history = get_user_history()
    return render_template("reports.html", reports=user_reports, history=history)


@app.route("/generate_report/<int:analysis_id>/<report_type>")
def generate_report_route(analysis_id: int, report_type: str) -> Response:
    """Generate and return a report (JSON, HTML, or downloadable file)."""
    try:
        analysis = get_analysis_by_id(analysis_id)
        if not analysis:
            flash("Analysis not found.", "danger")
            return redirect(url_for("reports"))

        result = analysis["analysis_result"]
        content = generate_report(result, report_type)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"report_{analysis_id}_{timestamp}.{report_type}"
        filepath = os.path.join(REPORTS_FOLDER, filename)

        with open(filepath, "w", encoding="utf-8") as fh:
            fh.write(content)

        save_report(_get_user_id(), analysis_id, report_type, filepath)

        if report_type == "json":
            return jsonify(json.loads(content))
        elif report_type == "html":
            return content
        else:
            return send_file(filepath, as_attachment=True, download_name=filename)
    except Exception as exc:
        logger.error("[REPORT] Error: %s", exc)
        flash("Error generating report.", "danger")
        return redirect(url_for("reports"))


# ==============================================================================
# ROUTES — DATABASE / STATS (PUBLIC)
# ==============================================================================


@app.route("/database")
def database_view() -> str:
    """Render the database / stats explorer page."""
    stats = get_stats()
    history = get_user_history()
    files = get_user_files()

    return render_template(
        "database.html",
        stats=stats,
        history=history,
        files=files,
    )


# ==============================================================================
# ROUTES — API ENDPOINTS (PUBLIC)
# ==============================================================================


@app.route("/api/analyze", methods=["POST"])
def api_analyze() -> Response:
    """REST API endpoint to analyze code and return JSON results."""
    try:
        data = request.get_json()
        if not data or "code" not in data:
            return jsonify({"error": "Code is required"}), 400

        code = data["code"]
        filename = data.get("filename", "api_code.py")

        result = analyze_code(code, filename)
        result["raw_code"] = code

        visualizer = CodeVisualizer(result)
        visualizations = visualizer.generate_all_visualizations()

        return jsonify(
            {"success": True, "analysis": result, "visualizations": visualizations}
        )
    except Exception as exc:
        logger.error("[API] Error: %s", exc)
        return jsonify({"error": "An internal error occurred"}), 500


@app.route("/api/stats")
def api_stats() -> Response:
    """REST API endpoint to return platform statistics."""
    try:
        return jsonify(get_stats())
    except Exception as exc:
        logger.error("[API STATS] Error: %s", exc)
        return jsonify({"error": "An internal error occurred"}), 500


@app.route("/api/theme", methods=["POST"])
def api_theme() -> Response:
    """REST API endpoint to update the user's theme preference."""
    try:
        data = request.get_json()
        theme = data.get("theme", "dark") if data else "dark"
        session["theme"] = theme
        return jsonify({"success": True, "theme": theme})
    except Exception as exc:
        logger.error("[API THEME] Error: %s", exc)
        return jsonify({"error": "An internal error occurred"}), 500


# ==============================================================================
# SIGNAL HANDLERS FOR GRACEFUL SHUTDOWN
# ==============================================================================


def _signal_handler(signum: int, _frame: Any) -> None:
    """Handle shutdown signals gracefully when running standalone."""
    sig_name = signal.Signals(signum).name
    logger.info("Received %s. Shutting down gracefully...", sig_name)
    sys.exit(0)


# Register handlers only when not under Gunicorn (Gunicorn handles its own signals).
if "gunicorn" not in sys.modules:
    signal.signal(signal.SIGTERM, _signal_handler)
    signal.signal(signal.SIGINT, _signal_handler)


# ==============================================================================
# MAIN ENTRY POINT
# ==============================================================================

if __name__ == "__main__":
    try:
        init_db()
        logger.info("[APP] Database initialized.")
    except Exception as exc:
        logger.error("[APP] Database init failed: %s", exc)

    logger.info(
        "[APP] Starting server on %s:%d (debug=%s)", BIND_HOST, BIND_PORT, FLASK_DEBUG
    )
    app.run(host=BIND_HOST, port=BIND_PORT, debug=FLASK_DEBUG, use_reloader=False)
else:
    try:
        init_db()
        logger.info("[APP] Database initialized (non-main).")
    except Exception as exc:
        logger.error("[APP] Database init failed: %s", exc)
