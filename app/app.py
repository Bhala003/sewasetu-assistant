# -*- coding: utf-8 -*-
"""
Sewa Setu - Old Age Pension Portal
Government of Purvanchal, Department of Social Welfare

Developed by: Netlink Infosolutions Pvt Ltd (2023)
Maintained in-house since 02/2026.
"""

import os
import io
import json
import re
import random
import hashlib
import secrets
import configparser
from pathlib import Path
from functools import lru_cache
import warnings
from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def now_ist():
    """The portal's clock is Indian Standard Time regardless of where the server runs."""
    return datetime.now(IST).replace(tzinfo=None)

import requests
import psycopg2
import pymupdf
import pytesseract
from PIL import Image, ImageOps
from flask import (Flask, request, session, redirect, url_for, render_template,
                   flash, send_file, abort)
from fpdf import FPDF

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

config = configparser.ConfigParser()
config.read(os.path.join(BASE_DIR, "config", "app.ini"))

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or config.get("app", "secret_key")
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("SESSION_COOKIE_SECURE", "").lower() == "true"
SMS_DEBUG_ADMIN_ONLY = os.environ.get("SMS_DEBUG_ADMIN_ONLY", "false").lower() == "true"
# Two hours: elderly applicants fill the form slowly; the draft lives in the session.
app.config["PERMANENT_SESSION_LIFETIME"] = 7200

ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

# An applicant may hold at most one application in these states at a time.
# WITHDRAWN and REJECTED applications do not block a fresh application. A
# correction-requested application remains active while the applicant responds.
ACTIVE_STATUSES = ("PENDING", "CORRECTION_REQUIRED", "APPROVED", "DEEMED_APPROVED")


class ActiveApplicationExists(Exception):
    def __init__(self, application):
        self.application = application


class IdentityReviewRequired(Exception):
    pass


class CorrectionApplicationNotFound(Exception):
    pass


class CorrectionNotRequired(Exception):
    pass

SMS_GATEWAY_URL = config.get("app", "sms_gateway_url")
OTP_VALIDITY_SECONDS = config.getint("app", "otp_validity_seconds")
UPLOAD_DIR = config.get("app", "upload_dir")
SCHEME_DEADLINE = datetime.strptime(config.get("pension", "scheme_deadline"),
                                    "%Y-%m-%d %H:%M")
MIN_AGE = config.getint("pension", "min_age")
SLA_DAYS = config.getint("pension", "sla_days")

BLOCKS = ["Sonari", "Rajapara", "Dhemaji Pathar", "Borgaon", "Namti", "Khelua"]

import logging
_logdir = "/var/log/sewasetu"
try:
    os.makedirs(_logdir, exist_ok=True)
    _fh = logging.FileHandler(os.path.join(_logdir, "sewasetu-app.log"))
    _fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s in app: %(message)s"))
    app.logger.addHandler(_fh)
    app.logger.setLevel(logging.INFO)
except Exception:
    pass


def get_db():
    return psycopg2.connect(
        host=os.environ.get("DB_HOST", config.get("database", "host")),
        port=os.environ.get("DB_PORT", config.get("database", "port")),
        dbname=os.environ.get("POSTGRES_DB", config.get("database", "name")),
        user=os.environ.get("POSTGRES_USER", config.get("database", "user")),
        password=os.environ.get("POSTGRES_PASSWORD", config.get("database", "password")),
    )


def ensure_bulk_decision_table(cur):
    """Install the additive bulk-review table on existing demo databases."""
    cur.execute("""
        CREATE TABLE IF NOT EXISTS officer_bulk_decisions (
            request_hash CHAR(64) PRIMARY KEY,
            officer_username VARCHAR(50) NOT NULL,
            officer_subject VARCHAR(80) NOT NULL,
            decision VARCHAR(10) NOT NULL CHECK (decision IN ('APPROVE', 'REJECT')),
            reason VARCHAR(1000) NOT NULL,
            application_numbers JSONB NOT NULL,
            assigned_blocks JSONB NOT NULL,
            created_at TIMESTAMP NOT NULL,
            expires_at TIMESTAMP NOT NULL,
            confirmed_at TIMESTAMP,
            executed_at TIMESTAMP
        )
    """)


def ensure_identity_review_tables(cur):
    """Add the duplicate-identity review tables to both new and existing DBs."""
    cur.execute("""
        CREATE TABLE IF NOT EXISTS application_identity_reviews (
            application_id INTEGER PRIMARY KEY REFERENCES applications(id),
            outcome VARCHAR(20) CHECK (outcome IN ('SAME_PERSON', 'DIFFERENT_PERSON')),
            reviewed_by VARCHAR(50),
            reviewed_at TIMESTAMP,
            CHECK ((outcome IS NULL AND reviewed_by IS NULL AND reviewed_at IS NULL)
                OR (outcome IS NOT NULL AND reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL))
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS application_identity_review_matches (
            application_id INTEGER NOT NULL REFERENCES application_identity_reviews(application_id),
            matched_application_id INTEGER NOT NULL REFERENCES applications(id),
            PRIMARY KEY (application_id, matched_application_id),
            CHECK (application_id <> matched_application_id)
        )
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_app_identity_name_dob
        ON applications (lower(regexp_replace(btrim(applicant_name), '[[:space:]]+', ' ', 'g')), dob)
    """)


def ensure_application_remarks_table(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS application_remarks (
            id SERIAL PRIMARY KEY,
            application_id INTEGER NOT NULL REFERENCES applications(id),
            author_role VARCHAR(12) NOT NULL CHECK (author_role IN ('ADMIN', 'APPLICANT')),
            author VARCHAR(80) NOT NULL,
            message VARCHAR(1000) NOT NULL,
            created_at TIMESTAMP NOT NULL
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_application_remarks_app_time "
                "ON application_remarks (application_id, created_at, id)")


def sanitize(value, maxlen=100):
    # Trim whitespace and cap at the column width, counting characters (not
    # bytes) so Assamese/Bangla names are stored intact.
    if value is None:
        return ""
    return value.strip()[:maxlen]


def hash_password(p):
    return hashlib.sha256(p.encode("utf-8")).hexdigest()


def send_sms(mobile, text):
    try:
        requests.post(SMS_GATEWAY_URL + "/api/send",
                      json={"to": mobile, "text": text}, timeout=5)
    except Exception as e:
        app.logger.error("sms gateway error: %s" % e)


def deadline_remaining():
    delta = SCHEME_DEADLINE - now_ist()
    if delta.total_seconds() <= 0:
        return None
    return int(delta.total_seconds() // 3600)


def new_application_no(cur):
    """Allocate a collision-free application number within the current transaction.

    The seed has historical application numbers but the schema does not enforce
    uniqueness. Lock each candidate before checking it so concurrent portal and
    MCP submissions cannot allocate the same number.
    """
    for _ in range(100):
        app_no = "SSP" + datetime.now().strftime("%y") + str(random.randint(100000, 999999))
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (app_no,))
        cur.execute("SELECT 1 FROM applications WHERE application_no = %s LIMIT 1", (app_no,))
        if cur.fetchone() is None:
            return app_no
    raise RuntimeError("Unable to allocate a unique application number")


def write_audit(cur, app_id, action, actor, note=""):
    cur.execute("INSERT INTO audit_log (application_id, action, actor, note, at) "
                "VALUES (%s, %s, %s, %s, %s)",
                (app_id, action, actor, note, datetime.now()))


# ---------------------------------------------------------------------------
# Scheme rules: the single source of truth for what an application must satisfy.
# Every channel that creates an application (the web form, any API, any batch
# import) MUST go through validate_application() and submit_application() so
# duplicate locks and identity-review flags stay consistent across channels.
# ---------------------------------------------------------------------------

def parse_dob(raw):
    try:
        return datetime.strptime((raw or "").strip(), "%d/%m/%Y").date()
    except ValueError:
        return None


def age_on(dob, on):
    return on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))


def age_proof_type_from_text(text):
    """Return a conservative category label; never return OCR text or ID values."""
    normalized = re.sub(r"[^A-Z0-9<>']+", " ", (text or "").upper())
    patterns = {
        "Aadhaar Card": r"\bAADHAAR\b|\bAADHAR\b|\bUIDAI\b|UNIQUE IDENTIFICATION AUTHORITY",
        "PAN Card": r"PERMANENT ACCOUNT NUMBER|\bPAN CARD\b|INCOME TAX DEPARTMENT",
        "Voter ID (EPIC)": r"ELECTOR'?S? PHOTO IDENTITY CARD|\bVOTER ID\b|\bEPIC(?: NO| NUMBER)?\b|ELECTION COMMISSION OF INDIA",
        "Passport": r"\bPASSPORT\b|P<IND",
    }
    matches = [label for label, pattern in patterns.items()
               if re.search(pattern, normalized)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        return "Unclear — more than one document label detected"
    return "Not identified automatically"


@lru_cache(maxsize=256)
def _classify_age_proof_cached(path_string, mtime_ns, file_size):
    """Run bounded local OCR and cache only the resulting category label."""
    path = Path(path_string)
    extracted_text = []
    try:
        # Keep untrusted uploads from consuming excessive memory or CPU.
        if file_size > 15 * 1024 * 1024:
            return "Could not identify automatically"
        if path.suffix.lower() == ".pdf":
            with pymupdf.open(path) as document:
                if document.is_encrypted or document.page_count == 0:
                    return "Not identified automatically"
                for page in list(document)[:2]:
                    extracted_text.append(page.get_text("text"))
                    bounds = page.rect
                    scale = min(1.5, 2400 / max(bounds.width, bounds.height, 1))
                    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                    image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
                    extracted_text.append(pytesseract.image_to_string(
                        image, lang="eng", config="--psm 6", timeout=6))
        else:
            Image.MAX_IMAGE_PIXELS = 20_000_000
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(path) as source:
                    image = ImageOps.exif_transpose(source).convert("RGB")
                    image.thumbnail((2400, 2400))
                    extracted_text.append(pytesseract.image_to_string(
                        image, lang="eng", config="--psm 6", timeout=6))
    except Exception:
        # OCR/rendering failures are an unknown category, never a decision failure.
        app.logger.info("local age-proof type detection could not read a document")
        return "Could not identify automatically"
    return age_proof_type_from_text(" ".join(extracted_text))


def classify_age_proof_document(doc_path):
    """Classify only a supported file stored under the configured upload root."""
    if not doc_path:
        return "No document uploaded"
    try:
        root = Path(UPLOAD_DIR).resolve()
        path = Path(doc_path).resolve()
        path.relative_to(root)
        if path.suffix.lower() not in {".pdf", ".jpg", ".jpeg", ".png"} or not path.is_file():
            return "Document unavailable"
        stat = path.stat()
        return _classify_age_proof_cached(str(path), stat.st_mtime_ns, stat.st_size)
    except (OSError, ValueError):
        return "Document unavailable"


def validate_application(data, doc_path):
    """Validate a complete application. Returns (errors, cleaned).

    `errors` is a list of plain-language problems (empty when valid);
    `cleaned` holds the normalised values ready for submit_application().
    """
    errors = []
    cleaned = {
        "applicant_name": sanitize(data.get("applicant_name")),
        "village": (data.get("village") or "").strip(),
        "block": (data.get("block") or "").strip(),
        "gender": data.get("gender") or "",
        "marital_status": data.get("marital_status") or "",
        "husband_name": (data.get("husband_name") or "").strip(),
        "husband_employer": "",  # no longer collected (not a scheme requirement)
        "bank_account": re.sub(r"[\s-]", "", data.get("bank_account") or ""),
        "ifsc": re.sub(r"[\s-]", "", (data.get("ifsc") or "")).upper(),
        "doc_path": doc_path or "",
        "dob": None,
    }
    for label, key in (("full name", "applicant_name"), ("village", "village"),
                       ("block", "block"), ("bank account", "bank_account")):
        if not cleaned[key]:
            errors.append("%s is required" % label)
    if cleaned["block"] and cleaned["block"] not in BLOCKS:
        errors.append("block must be one of: " + ", ".join(BLOCKS))
    if cleaned["bank_account"] and not re.fullmatch(r"\d{9,18}", cleaned["bank_account"]):
        errors.append("bank account number must be 9 to 18 digits")
    if cleaned["ifsc"] and not re.fullmatch(r"[A-Z]{4}0[A-Z0-9]{6}", cleaned["ifsc"]):
        errors.append("IFSC must be 11 characters, e.g. SBIN0003077")
    dob = parse_dob(data.get("dob"))
    if dob is None:
        errors.append("date of birth must be given as DD/MM/YYYY")
    else:
        cleaned["dob"] = dob
        if age_on(dob, now_ist().date()) < MIN_AGE:
            errors.append("applicant must be %d years of age or above" % MIN_AGE)
    if not cleaned["doc_path"]:
        errors.append("age proof document is required")
    if now_ist() > SCHEME_DEADLINE:
        errors.append("the application window has closed")
    return errors, cleaned


def active_application(cur, mobile):
    """The applicant's current live application, if any."""
    cur.execute("SELECT id, application_no, status FROM applications "
                "WHERE mobile = %s AND status IN %s "
                "ORDER BY submitted_at DESC LIMIT 1", (mobile, ACTIVE_STATUSES))
    return cur.fetchone()


def normalized_applicant_name(cur, value):
    """Normalize case and whitespace using the same rules as the DB match."""
    cur.execute("SELECT lower(regexp_replace(btrim(%s), '[[:space:]]+', ' ', 'g'))", (value or "",))
    return cur.fetchone()[0]


def find_cross_mobile_identity_matches(cur, mobile, cleaned, normalized_name):
    cur.execute(
        "SELECT id, application_no, mobile, block, village, status, submitted_at, doc_path "
        "FROM applications WHERE mobile <> %s AND dob = %s "
        "AND lower(regexp_replace(btrim(applicant_name), '[[:space:]]+', ' ', 'g')) = %s "
        "ORDER BY submitted_at, id",
        (mobile, cleaned["dob"], normalized_name))
    return cur.fetchall()


def submit_application(cur, mobile, cleaned):
    """Serialize per-mobile and per-identity submissions, then flag prior matches."""
    ensure_identity_review_tables(cur)
    normalized_name = normalized_applicant_name(cur, cleaned.get("applicant_name"))
    identity_key = "identity:%s:%s" % (normalized_name, cleaned["dob"].isoformat())
    # Acquire locks in the same order for every portal and MCP submission. This
    # closes races for the same mobile and for same-name/DOB attempts on new mobiles.
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("mobile:" + mobile,))
    cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (identity_key,))
    existing = active_application(cur, mobile)
    if existing:
        raise ActiveApplicationExists(existing)

    matches = find_cross_mobile_identity_matches(cur, mobile, cleaned, normalized_name)
    app_id, app_no = create_application(cur, mobile, cleaned)
    if matches:
        cur.execute("INSERT INTO application_identity_reviews (application_id) VALUES (%s)",
                    (app_id,))
        cur.executemany(
            "INSERT INTO application_identity_review_matches "
            "(application_id, matched_application_id) VALUES (%s, %s)",
            [(app_id, match[0]) for match in matches])
        prior_numbers = ", ".join(match[1] for match in matches if match[1])
        write_audit(cur, app_id, "IDENTITY_MATCH_FLAG", "system",
                    "Exact normalized name and date of birth matched earlier application(s): "
                    + prior_numbers[:350])
    return app_id, app_no, bool(matches)


def identity_review_is_open(cur, app_id):
    ensure_identity_review_tables(cur)
    cur.execute("SELECT reviewed_at FROM application_identity_reviews WHERE application_id = %s",
                (app_id,))
    row = cur.fetchone()
    return bool(row and row[0] is None)


def application_document_path(doc_path):
    """Resolve a stored upload only when it is a supported file under UPLOAD_DIR."""
    if not doc_path:
        return None
    upload_root = Path(UPLOAD_DIR).resolve()
    document_path = Path(doc_path).resolve()
    try:
        document_path.relative_to(upload_root)
    except ValueError:
        return None
    if not document_path.is_file() or document_path.suffix.lower() not in {".pdf", ".jpg", ".jpeg", ".png"}:
        return None
    return document_path


def create_application(cur, mobile, cleaned):
    """Insert a validated application; ensure the status-portal account exists.

    The caller commits. Returns (id, application_no).
    """
    app_no = new_application_no(cur)
    cur.execute(
        """INSERT INTO applications
           (application_no, applicant_name, mobile, dob, gender, marital_status,
            husband_name, husband_employer, village, block, bank_account, ifsc,
            doc_path, status, submitted_at)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'PENDING',%s)
           RETURNING id""",
        (app_no, cleaned["applicant_name"], mobile, cleaned["dob"], cleaned["gender"],
         cleaned["marital_status"], cleaned["husband_name"], cleaned["husband_employer"],
         cleaned["village"], cleaned["block"], cleaned["bank_account"], cleaned["ifsc"],
         cleaned["doc_path"], datetime.now()))
    new_id = cur.fetchone()[0]

    # status portal account; password is DOB as DDMMYYYY per dept. circular
    portal_pass = cleaned["dob"].strftime("%d%m%Y")
    cur.execute("SELECT count(*) FROM portal_users WHERE mobile = %s", (mobile,))
    if cur.fetchone()[0] == 0:
        cur.execute("INSERT INTO portal_users (mobile, password_hash) VALUES (%s,%s)",
                    (mobile, hash_password(portal_pass)))
    write_audit(cur, new_id, "SUBMIT", "applicant:%s" % mobile)
    return new_id, app_no


def resubmit_application_document(cur, app_id, mobile, doc_path, remark=""):
    """Replace proof on the authenticated applicant's correction-requested case."""
    ensure_application_remarks_table(cur)
    if application_document_path(doc_path) is None:
        raise ValueError("replacement document must be a supported file under the upload directory")
    remark = (remark or "").strip()
    if len(remark) > 1000:
        raise ValueError("remark must be 1,000 characters or fewer")
    cur.execute("SELECT application_no, status FROM applications "
                "WHERE id = %s AND mobile = %s FOR UPDATE", (app_id, mobile))
    row = cur.fetchone()
    if not row:
        raise CorrectionApplicationNotFound()
    if row[1] != "CORRECTION_REQUIRED":
        raise CorrectionNotRequired()
    cur.execute("UPDATE applications SET doc_path = %s, status = 'PENDING' "
                "WHERE id = %s AND mobile = %s AND status = 'CORRECTION_REQUIRED'",
                (doc_path, app_id, mobile))
    if cur.rowcount != 1:
        raise CorrectionNotRequired()
    write_audit(cur, app_id, "DOCUMENT_RESUBMITTED", "applicant:%s" % mobile,
                "Applicant uploaded replacement proof")
    if remark:
        cur.execute("INSERT INTO application_remarks "
                    "(application_id, author_role, author, message, created_at) "
                    "VALUES (%s, 'APPLICANT', %s, %s, %s)",
                    (app_id, mobile, remark, datetime.now()))
        write_audit(cur, app_id, "APPLICANT_REMARK", "applicant:%s" % mobile,
                    "Applicant added a remark; text is in the application remarks thread")
    return row[0]


def withdraw_pending_application(cur, app_id, mobile):
    """Applicant can withdraw their own pending or correction-requested application."""
    cur.execute("UPDATE applications SET status = 'WITHDRAWN', decided_at = %s, "
                "decided_by = 'APPLICANT' WHERE id = %s AND mobile = %s "
                "AND status IN ('PENDING', 'CORRECTION_REQUIRED') RETURNING application_no",
                (datetime.now(), app_id, mobile))
    row = cur.fetchone()
    if row:
        write_audit(cur, app_id, "WITHDRAW", "applicant:%s" % mobile)
    return row[0] if row else None


def decide_pending_application(cur, app_id, new_status, actor, note):
    """Shared pending-only officer decision transition for portal and MCP."""
    if new_status not in ("APPROVED", "REJECTED"):
        raise ValueError("decision must be APPROVED or REJECTED")
    if identity_review_is_open(cur, app_id):
        raise IdentityReviewRequired()
    decided_at = datetime.now()
    cur.execute("UPDATE applications SET status = %s, decided_at = %s, decided_by = %s "
                "WHERE id = %s AND status = 'PENDING' RETURNING application_no",
                (new_status, decided_at, actor, app_id))
    row = cur.fetchone()
    if row:
        write_audit(cur, app_id, new_status, "admin:%s" % actor, note)
        return row[0], decided_at
    return None


# ---------------------------------------------------------------------------
# Public pages
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html", hours_left=deadline_remaining())


@app.route("/about")
def about():
    return render_template("about.html")


@app.route("/eval-dashboard")
def eval_dashboard():
    """Public-safe synthetic evaluation summary; never load raw run artifacts."""
    report_path = os.path.join(BASE_DIR, "eval_results_public.json")
    try:
        with open(report_path, "r", encoding="utf-8") as report_file:
            report = json.load(report_file)
    except (OSError, ValueError):
        app.logger.exception("public evaluation summary is unavailable")
        abort(503)
    checks = report.get("checks", [])
    passed = sum(1 for check in checks if check.get("result") == "PASS")
    return render_template("eval_dashboard.html", report=report, checks=checks,
                           passed=passed, total=len(checks))


@app.route("/__gateway/", defaults={"subpath": ""})
@app.route("/__gateway/<path:subpath>")
def gateway_proxy(subpath):
    # Convenience proxy to the internal SMS gateway, so the OTP inbox is reachable
    # on the main site without opening a second port on the host. The gateway
    # itself runs only on the internal network.
    if SMS_DEBUG_ADMIN_ONLY and not session.get("admin"):
        flash("Sign in as a department officer to open the simulated SMS console.")
        return redirect(url_for("admin_login"))
    try:
        r = requests.get(SMS_GATEWAY_URL + "/" + subpath,
                         params=request.args, timeout=5)
        return (r.content, r.status_code,
                {"Content-Type": r.headers.get("Content-Type", "text/html")})
    except Exception as e:
        return ("SMS gateway unreachable: %s" % e, 502)


# ---------------------------------------------------------------------------
# Application flow: mobile -> OTP -> form steps -> upload -> declaration
# ---------------------------------------------------------------------------

@app.route("/apply", methods=["GET", "POST"])
def apply():
    if deadline_remaining() is None:
        flash("The application window for this scheme has closed.")
        return redirect(url_for("index"))
    if request.method == "POST":
        mobile = request.form.get("mobile", "").strip()
        captcha = request.form.get("captcha", "")
        try:
            captcha_ok = int(captcha) == session.get("captcha_answer")
        except (ValueError, TypeError):
            captcha_ok = False
        if not captcha_ok:
            flash("Security check answer is incorrect. Please try again.")
            return render_template("apply.html", captcha_q=make_captcha())
        if len(mobile) != 10 or not mobile.isdigit():
            flash("Please enter a valid 10-digit mobile number.")
            return render_template("apply.html", captcha_q=make_captcha())
        code = str(random.randint(100000, 999999))
        conn = get_db()
        cur = conn.cursor()
        cur.execute("INSERT INTO otps (mobile, code, created_at) VALUES (%s, %s, %s)",
                    (mobile, code, datetime.now()))
        conn.commit()
        cur.close(); conn.close()
        send_sms(mobile, "Your Sewa Setu OTP is %s. Valid for 5 minutes." % code)
        session.permanent = True
        session["apply_mobile"] = mobile
        return redirect(url_for("verify"))
    return render_template("apply.html", captcha_q=make_captcha())


def make_captcha():
    a, b = random.randint(1, 9), random.randint(1, 9)
    session["captcha_answer"] = a + b
    return "%d + %d" % (a, b)


@app.route("/verify", methods=["GET", "POST"])
def verify():
    mobile = session.get("apply_mobile")
    if not mobile:
        return redirect(url_for("apply"))
    if request.method == "POST":
        code = request.form.get("otp", "").strip()
        conn = get_db()
        cur = conn.cursor()
        cur.execute("SELECT code, created_at FROM otps WHERE mobile = %s "
                    "ORDER BY id DESC LIMIT 1", (mobile,))
        row = cur.fetchone()
        cur.close(); conn.close()
        if row and row[0] == code:
            age = (datetime.now() - row[1]).total_seconds()
            if age > OTP_VALIDITY_SECONDS:
                app.logger.warning("otp expired mobile=%s age=%ds" % (mobile, int(age)))
                flash("OTP expired. Please request a new OTP.")
                return redirect(url_for("apply"))
            session["verified_mobile"] = mobile
            return redirect(url_for("form_step", step=1))
        flash("Invalid OTP.")
    return render_template("verify.html", mobile=mobile)


@app.route("/form/<int:step>", methods=["GET", "POST"])
def form_step(step):
    if not session.get("verified_mobile"):
        flash("Session expired. Please verify your mobile number again.")
        return redirect(url_for("apply"))
    if step not in (1, 2, 3):
        abort(404)
    if request.method == "POST":
        data = session.get("form_data", {})
        for k, v in request.form.items():
            data[k] = v
        session["form_data"] = data
        if step < 3:
            return redirect(url_for("form_step", step=step + 1))
        return redirect(url_for("upload"))
    return render_template("form_step%d.html" % step,
                           data=session.get("form_data", {}), blocks=BLOCKS)


@app.route("/upload", methods=["GET", "POST"])
def upload():
    if not session.get("verified_mobile"):
        flash("Session expired. Please verify your mobile number again.")
        return redirect(url_for("apply"))
    if request.method == "POST":
        f = request.files.get("document")
        if f is None or f.filename == "":
            flash("Please choose a file to upload (JPG, PNG or PDF, up to 5 MB).")
            return render_template("upload.html")
        filename = f.filename.lower()
        content = f.read()
        suffix = "." + filename.rsplit(".", 1)[-1] if "." in filename else ""
        if suffix not in (".pdf", ".jpg", ".jpeg", ".png"):
            flash("Please upload a JPG, PNG or PDF file.")
            return render_template("upload.html")
        if len(content) > 5 * 1024 * 1024:
            flash("File is larger than 5 MB. Please upload a smaller file.")
            return render_template("upload.html")
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        # Each submission must retain its own evidence. A predictable mobile +
        # original filename can overwrite a prior application's document before
        # the duplicate-mobile check runs at final submission.
        path = os.path.join(UPLOAD_DIR, secrets.token_hex(20) + suffix)
        with open(path, "wb") as out:
            out.write(content)
        session["doc_path"] = path
        return redirect(url_for("declaration"))
    return render_template("upload.html")


@app.route("/declaration", methods=["GET", "POST"])
def declaration():
    if not session.get("verified_mobile"):
        flash("Session expired. Please verify your mobile number again.")
        return redirect(url_for("apply"))
    if request.method == "POST":
        return handle_submission()
    # Preview everything before the applicant commits.
    data = session.get("form_data", {})
    errors, _ = validate_application(data, session.get("doc_path", ""))
    return render_template("declaration.html", data=data, errors=errors,
                           doc_name=os.path.basename(session.get("doc_path", "") or ""))


def handle_submission():
    mobile = session.get("verified_mobile")
    data = session.get("form_data", {})
    errors, cleaned = validate_application(data, session.get("doc_path", ""))
    if errors:
        flash("Please correct the following before submitting: " + "; ".join(errors) + ".")
        return redirect(url_for("form_step", step=1))

    conn = get_db()
    cur = conn.cursor()
    try:
        new_id, app_no, identity_review_required = submit_application(cur, mobile, cleaned)
        conn.commit()
    except ActiveApplicationExists as duplicate:
        conn.rollback()
        cur.close(); conn.close()
        existing = duplicate.application
        flash("Application %s (%s) already exists for this mobile number. A pending "
              "application can be withdrawn from the status portal if you need to "
              "apply afresh." % (existing[1], existing[2]))
        return redirect(url_for("index"))
    cur.close(); conn.close()

    session.pop("form_data", None)
    session.pop("doc_path", None)
    session.pop("verified_mobile", None)
    # The applicant just proved ownership of this mobile by OTP, so let them
    # see their application and download the acknowledgment without a second login.
    session["logged_in"] = True
    session["portal_mobile"] = mobile
    send_sms(mobile, "Sewa Setu: application %s received. Track at the status portal "
                     "with mobile no. and password (DOB as DDMMYYYY)." % app_no)
    if identity_review_required:
        app.logger.info("application %s flagged for human identity review", app_no)
    return render_template("confirmation.html", app_no=app_no, app_id=new_id)


def generate_acknowledgment(cur, app_id):
    cur.execute("SELECT application_no, applicant_name, mobile, dob, village, block, "
                "bank_account, ifsc, submitted_at, status FROM applications WHERE id = %s",
                (app_id,))
    row = cur.fetchone()
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 14)
    pdf.cell(0, 10, "GOVERNMENT OF PURVANCHAL", ln=1, align="C")
    pdf.set_font("Helvetica", "", 11)
    pdf.cell(0, 8, "Department of Social Welfare", ln=1, align="C")
    pdf.cell(0, 8, "Old Age Pension Scheme - Acknowledgment", ln=1, align="C")
    pdf.ln(4)
    # letterhead rules
    pdf.line(10, 12, 200, 12)
    pdf.line(10, 282, 200, 282)
    labels = ["Application No", "Applicant Name", "Mobile", "Date of Birth",
              "Village", "Block", "Bank Account", "IFSC", "Submitted At", "Status"]
    pdf.set_font("Helvetica", "", 10)
    for label, val in zip(labels, row):
        try:
            pdf.cell(60, 8, label, border=1)
            pdf.cell(0, 8, str(val), border=1, ln=1)
        except Exception:
            pdf.cell(0, 8, "?", border=1, ln=1)
    pdf.ln(6)
    pdf.set_font("Helvetica", "I", 9)
    pdf.multi_cell(0, 5, "This is a computer generated acknowledgment. Processing SLA "
                         "as per the Purvanchal Right to Public Services Act applies.")
    return bytes(pdf.output())


# ---------------------------------------------------------------------------
# Status portal (citizen login)
# ---------------------------------------------------------------------------

@app.route("/status", methods=["GET", "POST"])
def status_login():
    if request.method == "POST":
        mobile = request.form.get("mobile", "").strip()
        password = request.form.get("password", "")
        conn = get_db()
        cur = conn.cursor()
        cur.execute("SELECT password_hash FROM portal_users WHERE mobile = %s", (mobile,))
        row = cur.fetchone()
        cur.close(); conn.close()
        if row and row[0] == hash_password(password):
            session["logged_in"] = True
            session["portal_mobile"] = mobile
            conn = get_db()
            cur = conn.cursor()
            cur.execute("SELECT id FROM applications WHERE mobile = %s "
                        "ORDER BY submitted_at DESC LIMIT 1", (mobile,))
            r = cur.fetchone()
            cur.close(); conn.close()
            if r:
                return redirect(url_for("view_application", app_id=r[0]))
            flash("No application found for this mobile number.")
            return redirect(url_for("status_login"))
        flash("Mobile number or password is incorrect. The password is your date of "
              "birth as DDMMYYYY.")
    return render_template("status_login.html")


@app.route("/application/<int:app_id>")
def view_application(app_id):
    if not session.get("logged_in"):
        flash("Please login to view application status.")
        return redirect(url_for("status_login"))
    conn = get_db()
    cur = conn.cursor()
    ensure_application_remarks_table(cur)
    conn.commit()
    cur.execute("SELECT application_no, applicant_name, mobile, dob, village, block, "
                "bank_account, ifsc, status, submitted_at, decided_at "
                "FROM applications WHERE id = %s AND mobile = %s",
                (app_id, session.get("portal_mobile")))
    row = cur.fetchone()
    if not row:
        cur.close(); conn.close()
        abort(404)
    cur.execute("SELECT author_role, author, message, created_at FROM application_remarks "
                "WHERE application_id = %s ORDER BY created_at, id", (app_id,))
    remarks = cur.fetchall()
    cur.close(); conn.close()
    applicant_action_csrf = session.get("applicant_action_csrf")
    if not applicant_action_csrf:
        applicant_action_csrf = secrets.token_urlsafe(32)
        session["applicant_action_csrf"] = applicant_action_csrf
    return render_template("application.html", a=row, app_id=app_id,
                           remarks=remarks, applicant_action_csrf=applicant_action_csrf)


@app.route("/application/<int:app_id>/correction", methods=["POST"])
def applicant_correction(app_id):
    """Let an authenticated owner replace requested proof and exchange remarks."""
    if not session.get("logged_in") or not session.get("portal_mobile"):
        flash("Please login to update your application.")
        return redirect(url_for("status_login"))
    submitted_token = request.form.get("csrf_token", "")
    session_token = session.get("applicant_action_csrf", "")
    if not session_token or not secrets.compare_digest(submitted_token, session_token):
        abort(400, description="The update form expired. Reload your application and try again.")

    conn = get_db()
    cur = conn.cursor()
    try:
        ensure_application_remarks_table(cur)
        cur.execute("SELECT application_no, status FROM applications "
                    "WHERE id = %s AND mobile = %s FOR UPDATE",
                    (app_id, session["portal_mobile"]))
        owned = cur.fetchone()
        if not owned:
            conn.rollback()
            abort(404)
        app_no, status = owned
        if status not in ("PENDING", "CORRECTION_REQUIRED"):
            conn.rollback()
            abort(409, description="This application is no longer open for updates.")

        remark = (request.form.get("remark") or "").strip()
        if len(remark) > 1000:
            abort(400, description="Remarks must be 1,000 characters or fewer.")
        upload = request.files.get("document")
        has_upload = bool(upload and upload.filename)
        if not remark and not has_upload:
            abort(400, description="Add a remark or upload the requested document.")
        if has_upload and status != "CORRECTION_REQUIRED":
            abort(409, description="An updated document can be uploaded after the admin requests a correction.")

        new_path = None
        if has_upload:
            suffix = Path(upload.filename).suffix.lower()
            if suffix not in {".pdf", ".jpg", ".jpeg", ".png"}:
                abort(400, description="Upload a JPG, PNG, or PDF file.")
            content = upload.read(5 * 1024 * 1024 + 1)
            if not content or len(content) > 5 * 1024 * 1024:
                abort(400, description="The document must be non-empty and no larger than 5 MB.")
            os.makedirs(UPLOAD_DIR, exist_ok=True)
            new_path = os.path.join(UPLOAD_DIR, secrets.token_hex(20) + suffix)
            with open(new_path, "wb") as output:
                output.write(content)
            try:
                resubmit_application_document(cur, app_id, session["portal_mobile"], new_path, remark)
                remark = ""
            except CorrectionApplicationNotFound:
                conn.rollback()
                abort(404)
            except CorrectionNotRequired:
                conn.rollback()
                abort(409, description="The application changed while you were uploading.")
        if remark:
            cur.execute("INSERT INTO application_remarks "
                        "(application_id, author_role, author, message, created_at) "
                        "VALUES (%s, 'APPLICANT', %s, %s, %s)",
                        (app_id, session["portal_mobile"], remark, datetime.now()))
            write_audit(cur, app_id, "APPLICANT_REMARK", "applicant:%s" % session["portal_mobile"],
                        "Applicant added a remark; text is in the application remarks thread")
        conn.commit()
        flash("Your document and remarks were sent to the admin." if has_upload else "Your remark was sent to the admin.")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close(); conn.close()
    return redirect(url_for("view_application", app_id=app_id))


@app.route("/application/<int:app_id>/withdraw", methods=["POST"])
def withdraw_application(app_id):
    """Applicant withdraws their own pending or correction-requested application."""
    if not session.get("logged_in") or not session.get("portal_mobile"):
        flash("Please login to manage your application.")
        return redirect(url_for("status_login"))
    mobile = session["portal_mobile"]
    conn = get_db()
    cur = conn.cursor()
    app_no = withdraw_pending_application(cur, app_id, mobile)
    if app_no:
        conn.commit()
        flash("Application %s has been withdrawn. You may submit a new application." % app_no)
    else:
        flash("Only a pending application can be withdrawn.")
    cur.close(); conn.close()
    return redirect(url_for("view_application", app_id=app_id))


@app.route("/ack/<int:app_id>.pdf")
def ack_pdf(app_id):
    if not session.get("admin"):
        conn0 = get_db(); c0 = conn0.cursor()
        c0.execute("SELECT 1 FROM applications WHERE id = %s AND mobile = %s",
                   (app_id, session.get("portal_mobile")))
        owned = c0.fetchone()
        c0.close(); conn0.close()
        if not owned:
            abort(403)
    path = os.path.join(UPLOAD_DIR, "ack", "%d.pdf" % app_id)
    if not os.path.exists(path):
        conn = get_db()
        cur = conn.cursor()
        cur.execute("SELECT id FROM applications WHERE id = %s", (app_id,))
        if not cur.fetchone():
            cur.close(); conn.close()
            abort(404)
        data = generate_acknowledgment(cur, app_id)
        cur.close(); conn.close()
        return send_file(io.BytesIO(data), mimetype="application/pdf")
    return send_file(path, mimetype="application/pdf")


@app.route("/status/reset", methods=["GET", "POST"])
def reset_password():
    if request.method == "POST":
        mobile = request.form.get("mobile", "")
        conn = get_db()
        cur = conn.cursor()
        # fetch account for reset
        cur.execute("SELECT mobile FROM portal_users WHERE mobile = %s", (mobile,))
        row = cur.fetchone()
        if row:
            cur.execute("SELECT dob FROM applications WHERE mobile = %s LIMIT 1", (mobile,))
            r2 = cur.fetchone()
            if r2:
                newpass = r2[0].strftime("%d%m%Y")
                cur.execute("UPDATE portal_users SET password_hash = %s WHERE mobile = %s",
                            (hash_password(newpass), row[0]))
                conn.commit()
                send_sms(row[0], "Sewa Setu: your password has been reset to your "
                                 "date of birth (DDMMYYYY).")
        cur.close(); conn.close()
        flash("If the mobile number exists, the password has been reset and sent by SMS.")
    return render_template("reset.html")


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------

@app.route("/admin", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        if (ADMIN_PASSWORD and request.form.get("username") == ADMIN_USERNAME and
                request.form.get("password") == ADMIN_PASSWORD):
            session["logged_in"] = True
            session["admin"] = True
            session["admin_user"] = ADMIN_USERNAME
            return redirect(url_for("admin_dashboard"))
        flash("Invalid credentials.")
    return render_template("admin_login.html")


@app.route("/admin/dashboard")
def admin_dashboard():
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    conn = get_db()
    cur = conn.cursor()
    ensure_identity_review_tables(cur)
    conn.commit()
    cur.execute("SELECT status, count(*) FROM applications GROUP BY status")
    by_status = cur.fetchall()
    cur.execute("SELECT count(*) FROM applications WHERE status = 'PENDING' "
                "AND submitted_at < %s", (datetime.now() - timedelta(days=SLA_DAYS),))
    overdue = cur.fetchone()[0]
    cur.execute("SELECT block, count(*) FROM applications WHERE status = 'PENDING' "
                "GROUP BY block ORDER BY count(*) DESC")
    by_block = cur.fetchall()
    cur.execute("SELECT count(*) FROM application_identity_reviews WHERE reviewed_at IS NULL")
    identity_review_open = cur.fetchone()[0]
    cur.close(); conn.close()
    return render_template("admin_dashboard.html", by_status=by_status,
                           overdue=overdue, by_block=by_block, sla=SLA_DAYS,
                           identity_review_open=identity_review_open)


@app.route("/admin/applications")
def admin_list():
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    allowed_statuses = {"PENDING", "CORRECTION_REQUIRED", "APPROVED", "REJECTED", "DEEMED_APPROVED", "WITHDRAWN"}
    status = request.args.get("status", "PENDING").strip().upper()
    if status not in allowed_statuses | {"ALL"}:
        abort(400, description="Choose a valid application status.")
    application_no = request.args.get("application_no", "").strip()[:30].upper()
    applicant_name = request.args.get("applicant_name", "").strip()[:80]
    mobile = request.args.get("mobile", "").strip()
    if mobile and not re.fullmatch(r"\d{10}", mobile):
        abort(400, description="Enter a 10-digit mobile number for an exact search.")
    block = request.args.get("block", "").strip()
    if block and block not in BLOCKS:
        abort(400, description="Choose a block from the list.")
    village = request.args.get("village", "").strip()[:80]
    submitted_from = request.args.get("submitted_from", "").strip()
    submitted_to = request.args.get("submitted_to", "").strip()
    document_state = request.args.get("document_state", "ALL").strip().upper()
    if document_state not in {"ALL", "UPLOADED", "MISSING"}:
        abort(400, description="Choose a valid document filter.")
    identity_review = request.args.get("identity_review", "ALL").strip().upper()
    if identity_review not in {"ALL", "OPEN", "REVIEWED", "NONE"}:
        abort(400, description="Choose a valid identity-review filter.")
    sort = request.args.get("sort", "OLDEST").strip().upper()
    sort_options = {
        "OLDEST": "submitted_at ASC, id ASC",
        "NEWEST": "submitted_at DESC, id DESC",
        "NAME_ASC": "applicant_name ASC, id ASC",
        "NAME_DESC": "applicant_name DESC, id DESC",
    }
    if sort not in sort_options:
        abort(400, description="Choose a valid sort order.")
    try:
        page = max(1, int(request.args.get("page", "1")))
    except ValueError:
        abort(400, description="Page must be a positive number.")

    def parse_filter_date(value):
        if not value:
            return None
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            abort(400, description="Enter dates in YYYY-MM-DD format.")
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            abort(400, description="Enter dates in YYYY-MM-DD format.")

    date_from = parse_filter_date(submitted_from)
    date_to = parse_filter_date(submitted_to)
    if date_from and date_to and date_from > date_to:
        abort(400, description="The start date must not be after the end date.")

    where = []
    params = []
    if status != "ALL":
        where.append("status = %s")
        params.append(status)
    if application_no:
        where.append("application_no = %s")
        params.append(application_no)
    if applicant_name:
        where.append("position(lower(%s) in lower(applicant_name)) > 0")
        params.append(applicant_name)
    if mobile:
        where.append("mobile = %s")
        params.append(mobile)
    if block:
        where.append("block = %s")
        params.append(block)
    if village:
        where.append("position(lower(%s) in lower(village)) > 0")
        params.append(village)
    if date_from:
        where.append("submitted_at >= %s")
        params.append(date_from)
    if date_to:
        where.append("submitted_at < %s")
        params.append(date_to + timedelta(days=1))
    if document_state == "UPLOADED":
        where.append("doc_path IS NOT NULL AND doc_path <> ''")
    elif document_state == "MISSING":
        where.append("(doc_path IS NULL OR doc_path = '')")
    if identity_review == "OPEN":
        where.append("EXISTS (SELECT 1 FROM application_identity_reviews ir "
                     "WHERE ir.application_id = applications.id AND ir.reviewed_at IS NULL)")
    elif identity_review == "REVIEWED":
        where.append("EXISTS (SELECT 1 FROM application_identity_reviews ir "
                     "WHERE ir.application_id = applications.id AND ir.reviewed_at IS NOT NULL)")
    elif identity_review == "NONE":
        where.append("NOT EXISTS (SELECT 1 FROM application_identity_reviews ir "
                     "WHERE ir.application_id = applications.id)")
    where_sql = " WHERE " + " AND ".join(where) if where else ""

    conn = get_db()
    cur = conn.cursor()
    ensure_identity_review_tables(cur)
    ensure_application_remarks_table(cur)
    conn.commit()
    cur.execute("SELECT count(*) FROM applications" + where_sql, params)
    total_count = cur.fetchone()[0]
    page_size = 50
    page_count = (total_count + page_size - 1) // page_size
    page = min(page, max(page_count, 1))
    cur.execute("SELECT id, application_no, applicant_name, mobile, block, village, status, "
                "submitted_at, doc_path, CASE WHEN EXISTS ("
                "SELECT 1 FROM application_identity_reviews ir WHERE ir.application_id = applications.id) "
                "THEN (SELECT CASE WHEN reviewed_at IS NULL THEN 'OPEN' ELSE 'REVIEWED' END "
                "FROM application_identity_reviews ir WHERE ir.application_id = applications.id) "
                "ELSE 'NONE' END FROM applications" + where_sql +
                " ORDER BY " + sort_options[sort] + " LIMIT %s OFFSET %s",
                params + [page_size, (page - 1) * page_size])
    fetched = cur.fetchall()
    cur.close(); conn.close()
    rows = [{
        "id": row[0], "application_no": row[1], "applicant_name": row[2],
        "mobile_masked": "••••" + str(row[3])[-4:] if row[3] else "—",
        "block": row[4], "village": row[5], "status": row[6],
        "submitted_at": row[7], "document_present": bool(row[8]),
        "identity_review_status": row[9],
    } for row in fetched]
    filter_args = {
        "status": status, "application_no": application_no,
        "applicant_name": applicant_name, "mobile": mobile, "block": block,
        "village": village, "submitted_from": submitted_from,
        "submitted_to": submitted_to, "document_state": document_state,
        "sort": sort, "identity_review": identity_review,
    }
    previous_url = url_for("admin_list", **filter_args, page=page - 1) if page > 1 else None
    next_url = url_for("admin_list", **filter_args, page=page + 1) if page < page_count else None
    return render_template("admin_list.html", rows=rows, status=status, page=page,
                           page_count=page_count, page_size=page_size,
                           total_count=total_count, filters=filter_args,
                           previous_url=previous_url, next_url=next_url, blocks=BLOCKS)


@app.route("/admin/application/<int:app_id>")
def admin_view(app_id):
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    conn = get_db()
    cur = conn.cursor()
    ensure_identity_review_tables(cur)
    ensure_application_remarks_table(cur)
    conn.commit()
    cur.execute("SELECT application_no, applicant_name, mobile, dob, gender, "
                "marital_status, village, block, bank_account, ifsc, doc_path, "
                "status, submitted_at, decided_at, decided_by "
                "FROM applications WHERE id = %s", (app_id,))
    row = cur.fetchone()
    if not row:
        cur.close(); conn.close()
        abort(404)
    cur.execute("SELECT at, action, actor, note FROM audit_log "
                "WHERE application_id = %s ORDER BY at ASC", (app_id,))
    audit = cur.fetchall()
    cur.execute("SELECT author_role, author, message, created_at FROM application_remarks "
                "WHERE application_id = %s ORDER BY created_at, id", (app_id,))
    remarks = cur.fetchall()
    cur.execute("SELECT outcome, reviewed_by, reviewed_at FROM application_identity_reviews "
                "WHERE application_id = %s", (app_id,))
    identity_review_row = cur.fetchone()
    identity_review = None
    identity_matches = []
    identity_documents_complete = False
    if identity_review_row:
        identity_review = {
            "outcome": identity_review_row[0],
            "reviewed_by": identity_review_row[1],
            "reviewed_at": identity_review_row[2],
            "open": identity_review_row[2] is None,
        }
        cur.execute(
            "SELECT a.id, a.application_no, a.mobile, a.block, a.village, a.status, "
            "a.submitted_at, a.doc_path "
            "FROM application_identity_review_matches m "
            "JOIN applications a ON a.id = m.matched_application_id "
            "WHERE m.application_id = %s ORDER BY a.submitted_at, a.id",
            (app_id,))
        identity_matches = [{
            "id": match[0], "application_no": match[1],
            "mobile_masked": "••••" + str(match[2])[-4:] if match[2] else "—",
            "block": match[3], "village": match[4], "status": match[5],
            "submitted_at": match[6],
            "document_present": application_document_path(match[7]) is not None,
        } for match in cur.fetchall()]
        identity_documents_complete = application_document_path(row[10]) is not None and all(
            match["document_present"] for match in identity_matches)
    cur.close(); conn.close()
    age_years = age_on(row[3], now_ist().date()) if row[3] else None
    age_eligible = age_years is not None and age_years >= MIN_AGE
    document_type = classify_age_proof_document(row[10])
    identity_review_csrf = session.get("identity_review_csrf")
    if not identity_review_csrf:
        identity_review_csrf = secrets.token_urlsafe(32)
        session["identity_review_csrf"] = identity_review_csrf
    return render_template("admin_view.html", a=row, app_id=app_id, audit=audit,
                           age_years=age_years, age_eligible=age_eligible,
                           minimum_age=MIN_AGE, document_type=document_type,
                           identity_review=identity_review,
                           identity_matches=identity_matches,
                           identity_documents_complete=identity_documents_complete,
                           remarks=remarks,
                           identity_review_csrf=identity_review_csrf)


@app.route("/admin/application/<int:app_id>/request-correction", methods=["POST"])
def admin_request_correction(app_id):
    if not session.get("admin"):
        abort(403)
    submitted_token = request.form.get("csrf_token", "")
    session_token = session.get("identity_review_csrf", "")
    if not session_token or not secrets.compare_digest(submitted_token, session_token):
        abort(400, description="The admin form expired. Reload the application and try again.")
    message = (request.form.get("remark") or "").strip()
    if not message or len(message) > 1000:
        abort(400, description="Explain what document or correction the applicant must provide (up to 1,000 characters).")

    conn = get_db()
    cur = conn.cursor()
    try:
        ensure_application_remarks_table(cur)
        cur.execute("SELECT application_no, mobile FROM applications WHERE id = %s AND status = 'PENDING' FOR UPDATE",
                    (app_id,))
        row = cur.fetchone()
        if not row:
            conn.rollback()
            abort(409, description="Only a pending application can be sent for correction.")
        cur.execute("UPDATE applications SET status = 'CORRECTION_REQUIRED' "
                    "WHERE id = %s AND status = 'PENDING'", (app_id,))
        cur.execute("INSERT INTO application_remarks "
                    "(application_id, author_role, author, message, created_at) "
                    "VALUES (%s, 'ADMIN', %s, %s, %s)",
                    (app_id, session.get("admin_user", ADMIN_USERNAME), message, datetime.now()))
        write_audit(cur, app_id, "CORRECTION_REQUESTED",
                    "admin:%s" % session.get("admin_user", ADMIN_USERNAME),
                    "Admin requested replacement or clearer proof; instructions are in the remarks thread")
        conn.commit()
        flash("Correction requested. The applicant can now upload replacement proof and reply in the status portal.")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close(); conn.close()
    portal_url = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    if portal_url:
        send_sms(row[1], "Sewa Setu: a document update is needed for application %s. Sign in at %s/status to view the admin's instructions and upload replacement proof. Do not send documents by SMS." % (row[0], portal_url))
    return redirect(url_for("admin_view", app_id=app_id))


@app.route("/admin/application/<int:app_id>/remark", methods=["POST"])
def admin_application_remark(app_id):
    if not session.get("admin"):
        abort(403)
    submitted_token = request.form.get("csrf_token", "")
    session_token = session.get("identity_review_csrf", "")
    if not session_token or not secrets.compare_digest(submitted_token, session_token):
        abort(400, description="The admin form expired. Reload the application and try again.")
    message = (request.form.get("remark") or "").strip()
    if not message or len(message) > 1000:
        abort(400, description="Remarks are required and limited to 1,000 characters.")
    conn = get_db()
    cur = conn.cursor()
    try:
        ensure_application_remarks_table(cur)
        cur.execute("SELECT status FROM applications WHERE id = %s FOR UPDATE", (app_id,))
        row = cur.fetchone()
        if not row:
            conn.rollback()
            abort(404)
        if row[0] not in ("PENDING", "CORRECTION_REQUIRED"):
            conn.rollback()
            abort(409, description="Remarks are closed because the application is no longer active.")
        cur.execute("INSERT INTO application_remarks "
                    "(application_id, author_role, author, message, created_at) "
                    "VALUES (%s, 'ADMIN', %s, %s, %s)",
                    (app_id, session.get("admin_user", ADMIN_USERNAME), message, datetime.now()))
        write_audit(cur, app_id, "ADMIN_REMARK", "admin:%s" % session.get("admin_user", ADMIN_USERNAME),
                    "Admin added a remark; text is in the application remarks thread")
        conn.commit()
        flash("Your remark was sent to the applicant.")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close(); conn.close()
    return redirect(url_for("admin_view", app_id=app_id))


@app.route("/admin/application/<int:app_id>/identity-review", methods=["POST"])
def admin_identity_review(app_id):
    """Record an officer's manual comparison of a flagged applicant's ID and photo."""
    if not session.get("admin"):
        abort(403)
    submitted_token = request.form.get("csrf_token", "")
    session_token = session.get("identity_review_csrf", "")
    if not session_token or not secrets.compare_digest(submitted_token, session_token):
        abort(400, description="The review form expired. Reload the application and try again.")
    if request.form.get("documents_compared") != "yes":
        abort(400, description="Confirm that you compared both uploaded documents.")
    outcome = request.form.get("outcome", "").strip().upper()
    if outcome not in {"SAME_PERSON", "DIFFERENT_PERSON"}:
        abort(400, description="Choose a valid identity review result.")

    conn = get_db()
    cur = conn.cursor()
    try:
        ensure_identity_review_tables(cur)
        cur.execute("SELECT a.doc_path, a.status FROM applications a WHERE a.id = %s FOR UPDATE", (app_id,))
        current_document = cur.fetchone()
        if not current_document or current_document[1] != "PENDING":
            conn.rollback()
            abort(409, description="The applicant must return the correction to review before identity review can be recorded.")
        cur.execute("SELECT prior.doc_path FROM application_identity_review_matches m "
                    "JOIN applications prior ON prior.id = m.matched_application_id "
                    "WHERE m.application_id = %s", (app_id,))
        earlier_documents = [row[0] for row in cur.fetchall()]
        document_paths = [current_document[0]] + earlier_documents
        if not earlier_documents or any(application_document_path(path) is None for path in document_paths):
            conn.rollback()
            abort(409, description="The current and earlier uploaded documents are required for identity review.")
        cur.execute("SELECT outcome, reviewed_at FROM application_identity_reviews "
                    "WHERE application_id = %s FOR UPDATE", (app_id,))
        review = cur.fetchone()
        if not review:
            conn.rollback()
            abort(404)
        if review[1] is not None:
            conn.rollback()
            flash("This identity review has already been recorded.")
            return redirect(url_for("admin_view", app_id=app_id))
        cur.execute("UPDATE application_identity_reviews SET outcome = %s, reviewed_by = %s, "
                    "reviewed_at = %s WHERE application_id = %s AND reviewed_at IS NULL",
                    (outcome, session.get("admin_user", ADMIN_USERNAME), now_ist(), app_id))
        if cur.rowcount != 1:
            conn.rollback()
            abort(409, description="This identity review changed while you were recording it.")
        write_audit(cur, app_id, "IDENTITY_REVIEW", "admin:%s" % session.get("admin_user", ADMIN_USERNAME),
                    "Manual uploaded ID-number/photo comparison recorded: " + outcome)
        conn.commit()
        flash("Identity review recorded. Continue with the normal case review and decision.")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close(); conn.close()
    return redirect(url_for("admin_view", app_id=app_id))


@app.route("/admin/application/<int:app_id>/document")
def admin_application_document(app_id):
    """Serve a proof file only to an authenticated admin or its applicant."""
    if not session.get("admin") and not (session.get("logged_in") and session.get("portal_mobile")):
        return redirect(url_for("status_login"))
    conn = get_db()
    cur = conn.cursor()
    if session.get("admin"):
        cur.execute("SELECT doc_path FROM applications WHERE id = %s", (app_id,))
    else:
        cur.execute("SELECT doc_path FROM applications WHERE id = %s AND mobile = %s",
                    (app_id, session["portal_mobile"]))
    row = cur.fetchone()
    cur.close(); conn.close()
    if not row or not row[0]:
        abort(404)

    document_path = application_document_path(row[0])
    if document_path is None:
        app.logger.warning("refusing document outside upload directory for application id=%s", app_id)
        abort(404)

    content_types = {
        ".pdf": "application/pdf",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
    }
    mimetype = content_types.get(document_path.suffix.lower())
    if not mimetype:
        abort(404)
    response = send_file(document_path, mimetype=mimetype, as_attachment=False,
                         download_name=document_path.name, conditional=True)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
    return response


def _bulk_decision_request(cur, request_hash):
    cur.execute("SELECT officer_username, officer_subject, decision, reason, "
                "application_numbers, assigned_blocks, created_at, expires_at, "
                "confirmed_at, executed_at FROM officer_bulk_decisions "
                "WHERE request_hash = %s", (request_hash,))
    return cur.fetchone()


def _render_bulk_decision(request_hash, bulk_request, message=None):
    conn = get_db()
    cur = conn.cursor()
    ensure_identity_review_tables(cur)
    conn.commit()
    cur.execute("SELECT 1 FROM applications a JOIN application_identity_reviews r "
                "ON r.application_id = a.id WHERE a.application_no = ANY(%s) "
                "AND r.reviewed_at IS NULL LIMIT 1", (bulk_request[4],))
    if cur.fetchone():
        cur.close(); conn.close()
        abort(409, description="A selected case requires a manual identity review before a decision.")
    cur.execute("SELECT id, application_no, applicant_name, dob, village, block, doc_path, status "
                "FROM applications WHERE application_no = ANY(%s) AND block = ANY(%s) "
                "ORDER BY submitted_at, id",
                (bulk_request[4], bulk_request[5]))
    cases = cur.fetchall()
    cur.close(); conn.close()
    if len(cases) != len(bulk_request[4]) or any(row[7] != "PENDING" for row in cases):
        abort(409, description="One or more selected applications are no longer pending or in scope.")
    return render_template("admin_bulk_decision.html", cases=cases,
                           request_hash=request_hash, decision=bulk_request[2],
                           reason=bulk_request[3], expires_at=bulk_request[7], message=message)


@app.route("/admin/bulk-decision/<token>", methods=["GET", "POST"])
def admin_bulk_decision(token):
    """Show and explicitly confirm a short-lived, exact-list bulk decision."""
    if not session.get("admin"):
        return redirect(url_for("admin_login"))
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,100}", token):
        abort(404)
    request_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    conn = get_db()
    cur = conn.cursor()
    ensure_bulk_decision_table(cur)
    bulk_request = _bulk_decision_request(cur, request_hash)
    cur.close(); conn.close()
    if not bulk_request:
        abort(404)
    if session.get("admin_user") != bulk_request[0]:
        abort(403)
    if bulk_request[9] is not None:
        return render_template("admin_bulk_decision_result.html", decision=bulk_request[2],
                               reason=bulk_request[3], application_numbers=bulk_request[4],
                               officer=bulk_request[0], executed_at=bulk_request[9])
    if bulk_request[7] < datetime.now():
        abort(410, description="This bulk review link has expired. Ask the officer assistant to prepare it again.")
    if request.method == "GET":
        return _render_bulk_decision(request_hash, bulk_request)

    submitted = request.form.getlist("reviewed_application")
    expected = [str(number) for number in bulk_request[4]]
    if sorted(submitted) != sorted(expected) or len(submitted) != len(set(submitted)):
        return _render_bulk_decision(
            request_hash, bulk_request,
            "Review and check every selected case before confirming this batch.")
    if request.form.get("confirm") != "CONFIRM":
        return _render_bulk_decision(request_hash, bulk_request,
                                     "Confirm the exact batch action to continue.")

    new_status = "APPROVED" if bulk_request[2] == "APPROVE" else "REJECTED"
    conn = get_db()
    cur = conn.cursor()
    try:
        ensure_bulk_decision_table(cur)
        ensure_identity_review_tables(cur)
        current_request = _bulk_decision_request(cur, request_hash)
        if (not current_request or current_request[0] != session.get("admin_user")
                or current_request[9] is not None or current_request[7] < datetime.now()):
            conn.rollback()
            abort(409, description="This review request expired or was already used.")
        cur.execute("SELECT id, application_no, status, block FROM applications "
                    "WHERE application_no = ANY(%s) ORDER BY id FOR UPDATE",
                    (current_request[4],))
        rows = cur.fetchall()
        assigned_blocks = set(current_request[5])
        if (len(rows) != len(current_request[4])
                or any(row[2] != "PENDING" or row[3] not in assigned_blocks for row in rows)):
            conn.rollback()
            abort(409, description="A selected case is no longer pending or in the officer's assignment.")
        cur.execute("SELECT 1 FROM application_identity_reviews WHERE application_id = ANY(%s) "
                    "AND reviewed_at IS NULL LIMIT 1", ([row[0] for row in rows],))
        if cur.fetchone():
            conn.rollback()
            abort(409, description="A selected case requires a manual identity review before a decision.")
        results = []
        for app_id, app_no, _status, _block in rows:
            result = decide_pending_application(cur, app_id, new_status,
                                                current_request[0], current_request[3])
            if not result:
                conn.rollback()
                abort(409, description="A case changed while the batch was being applied; no decisions were saved.")
            results.append(result[0])
        cur.execute("UPDATE officer_bulk_decisions SET confirmed_at = %s, executed_at = %s "
                    "WHERE request_hash = %s AND executed_at IS NULL",
                    (datetime.now(), datetime.now(), request_hash))
        if cur.rowcount != 1:
            conn.rollback()
            abort(409, description="This bulk request has already been used.")
        conn.commit()
        return render_template("admin_bulk_decision_result.html", decision=current_request[2],
                               reason=current_request[3], application_numbers=results,
                               officer=current_request[0], executed_at=datetime.now())
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close(); conn.close()


def _admin_decide(app_id, new_status, note):
    """Approve/reject a PENDING application, recording who decided and when."""
    if not session.get("admin"):
        abort(403)
    actor = session.get("admin_user", ADMIN_USERNAME)
    conn = get_db()
    cur = conn.cursor()
    try:
        result = decide_pending_application(cur, app_id, new_status, actor, note)
        if result:
            conn.commit()
            flash("Application %s %s." % (result[0], new_status.lower()))
        else:
            flash("Only a pending application can be decided.")
    except IdentityReviewRequired:
        conn.rollback()
        flash("Record the required manual identity review before deciding this application.")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close(); conn.close()
    return redirect(url_for("admin_view", app_id=app_id))


@app.route("/admin/approve/<int:app_id>", methods=["POST"])
def admin_approve(app_id):
    return _admin_decide(app_id, "APPROVED", request.form.get("note", ""))


@app.route("/admin/reject/<int:app_id>", methods=["POST"])
def admin_reject(app_id):
    return _admin_decide(app_id, "REJECTED", request.form.get("note", ""))


from oauth import oauth as _oauth_blueprint   # noqa: E402  (needs the definitions above)
app.register_blueprint(_oauth_blueprint)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False)
