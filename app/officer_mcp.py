"""Officer-facing MCP service for the assigned synthetic block-officer role."""
import asyncio
import base64
import binascii
import hashlib
import json
import os
import re
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlparse

import jwt
from jwt.algorithms import RSAAlgorithm
from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl

import app as portal
import oauth as portal_oauth


ISSUER = os.environ.get("PORTAL_OAUTH_ISSUER", "http://localhost:8000").rstrip("/")
RESOURCE = os.environ.get("OFFICER_MCP_PUBLIC_URL", "http://localhost:8002/mcp").rstrip("/")
ASSIGNED_BLOCKS = {block.strip() for block in os.environ.get(
    "OFFICER_BLOCKS", "Sonari,Rajapara,Borgaon").split(",") if block.strip()}
REVIEW_TTL = 15 * 60
MAX_REVIEWED = 1000


class PortalTokenVerifier(TokenVerifier):
    """Accept only signed portal access tokens addressed to this officer MCP."""

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            header = jwt.get_unverified_header(token)
            jwk = next((key for key in portal_oauth.public_jwks()["keys"]
                        if key.get("kid") == header.get("kid")), None)
            if not jwk or header.get("alg") != "RS256":
                return None
            claims = jwt.decode(token, RSAAlgorithm.from_jwk(jwk), algorithms=["RS256"],
                                audience=RESOURCE, issuer=ISSUER)
            if claims.get("kind") != "access":
                return None
            scopes = ["officer"] if claims.get("role") == "officer" and claims.get("scope") == "officer" else []
            return AccessToken(
                token=token,
                client_id=str(claims.get("client_id", "")),
                scopes=scopes,
                expires_at=claims.get("exp"),
                resource=RESOURCE,
                subject=claims["sub"],
                claims=claims,
            )
        except (jwt.PyJWTError, StopIteration, KeyError, TypeError, ValueError):
            return None


token_verifier = PortalTokenVerifier()
_REVIEWED: dict[tuple[str, str], dict[str, Any]] = {}
_LOCK = asyncio.Lock()


def _tool_error(code: str, message: str, **details):
    raise ToolError(json.dumps({"code": code, "message": message, **details}, ensure_ascii=False))


async def _cleanup() -> None:
    while True:
        await asyncio.sleep(60)
        now = time.time()
        for key, item in list(_REVIEWED.items()):
            if item["expires"] <= now:
                _REVIEWED.pop(key, None)


@asynccontextmanager
async def _service_lifespan(_server):
    task = asyncio.create_task(_cleanup())
    try:
        yield {}
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


def _actor(ctx: Context) -> tuple[str, str]:
    access = get_access_token()
    if (not access or "officer" not in access.scopes
            or (access.claims or {}).get("role") != "officer"
            or not access.subject or not access.subject.startswith("officer:")):
        raise PermissionError("Sign in with an authorized officer account before continuing.")
    username = access.subject.split(":", 1)[1]
    if not username:
        raise PermissionError("The officer identity in this token is invalid.")
    return access.subject, username


def _masked_audit_actor(actor: str | None) -> str | None:
    """Keep applicant phone numbers out of officer AI context and queue output."""
    if actor and actor.startswith("applicant:"):
        mobile = actor.split(":", 1)[1]
        return "applicant:••••" + mobile[-4:]
    return actor


server = MCPServer(
    "Sewa Setu Block Officer Assistant",
    lifespan=_service_lifespan,
    token_verifier=token_verifier,
    auth=AuthSettings(
        issuer_url=ISSUER,
        resource_server_url=RESOURCE,
        required_scopes=["officer"],
        validate_token_resource=True,
    ),
)


@server.tool()
def list_pending_cases(ctx: Context, block: str | None = None,
                       application_no: str | None = None,
                       page_size: int = 20, cursor: str = "") -> dict[str, Any]:
    """List pending applications in this authenticated officer's assigned blocks."""
    _actor(ctx)
    if block is not None and block not in ASSIGNED_BLOCKS:
        _tool_error("BLOCK_OUT_OF_SCOPE", "That block is outside this officer's assignment.")
    if application_no is not None and not re.fullmatch(r"SSP\d{8}", application_no):
        _tool_error("VALIDATION_FAILED", "Enter an application number in the portal format.")
    page_size = max(1, min(int(page_size), 50))
    try:
        offset = int(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode("ascii")) if cursor else 0
        if offset < 0 or offset > 100000:
            raise ValueError
    except (ValueError, binascii.Error, UnicodeDecodeError):
        _tool_error("INVALID_CURSOR", "Refresh the pending queue and try again.")
    conn = portal.get_db(); cur = conn.cursor()
    portal.ensure_identity_review_tables(cur)
    conn.commit()
    filters = ["status = 'PENDING'", "block = ANY(%s)"]
    params = [sorted(ASSIGNED_BLOCKS)]
    if block:
        filters.append("block = %s")
        params.append(block)
    if application_no:
        filters.append("application_no = %s")
        params.append(application_no)
    query = ("SELECT id, application_no, applicant_name, village, block, submitted_at, "
             "EXISTS (SELECT 1 FROM application_identity_reviews ir "
             "WHERE ir.application_id = applications.id AND ir.reviewed_at IS NULL) "
             "FROM applications WHERE " + " AND ".join(filters) +
             " ORDER BY submitted_at ASC, id ASC LIMIT %s OFFSET %s")
    cur.execute(query, tuple(params + [page_size + 1, offset]))
    rows = cur.fetchall(); cur.close(); conn.close()
    more = len(rows) > page_size
    rows = rows[:page_size]
    now = datetime.now()
    cases = [{"application_no": row[1], "applicant_name": row[2], "village": row[3],
              "block": row[4], "submitted_at": row[5].isoformat() if row[5] else None,
              "days_waiting": max(0, (now - row[5]).days) if row[5] else None,
              "identity_review_required": row[6]} for row in rows]
    return {"cases": cases,
            "next_cursor": base64.urlsafe_b64encode(str(offset + page_size).encode("ascii")).decode("ascii").rstrip("=") if more else None}


@server.tool()
async def get_case_for_review(application_no: str, ctx: Context) -> dict[str, Any]:
    """Retrieve the assigned pending case details and audit history needed for review."""
    subject, _ = _actor(ctx)
    if not re.fullmatch(r"SSP\d{8}", application_no):
        _tool_error("APPLICATION_NOT_FOUND", "No assigned application with that number was found.")
    conn = portal.get_db(); cur = conn.cursor()
    portal.ensure_identity_review_tables(cur)
    conn.commit()
    cur.execute("SELECT id, application_no, applicant_name, mobile, dob, gender, marital_status, "
                "husband_name, village, block, bank_account, ifsc, status, submitted_at, decided_at, "
                "decided_by, doc_path FROM applications WHERE application_no = %s AND block = ANY(%s)",
                (application_no, sorted(ASSIGNED_BLOCKS)))
    row = cur.fetchone()
    if row:
        cur.execute("SELECT reviewed_at, outcome FROM application_identity_reviews "
                    "WHERE application_id = %s", (row[0],))
        identity_review = cur.fetchone()
        cur.execute("SELECT action, actor, note, at FROM audit_log WHERE application_id = %s ORDER BY at ASC",
                    (row[0],))
        audit = cur.fetchall()
    else:
        identity_review = None
        audit = []
    cur.close(); conn.close()
    if not row:
        _tool_error("APPLICATION_NOT_FOUND", "No assigned application with that number was found.")
    if row[12] != "PENDING":
        _tool_error("NOT_PENDING", "This application is no longer pending.")
    key = (subject, application_no)
    async with _LOCK:
        now = time.time()
        for old_key, item in list(_REVIEWED.items()):
            if item["expires"] <= now:
                _REVIEWED.pop(old_key, None)
        if len(_REVIEWED) >= MAX_REVIEWED and key not in _REVIEWED:
            oldest = min(_REVIEWED, key=lambda k: _REVIEWED[k]["created"])
            _REVIEWED.pop(oldest, None)
        _REVIEWED[key] = {"id": row[0], "created": now, "expires": now + REVIEW_TTL}
    public_base = os.environ.get("PUBLIC_BASE_URL", ISSUER).rstrip("/")
    masked_mobile = "••••" + str(row[3])[-4:]
    masked_bank = "••••" + str(row[10])[-4:] if row[10] else None
    age = portal.age_on(row[4], portal.now_ist().date()) if row[4] else None
    age_eligible = age is not None and age >= portal.MIN_AGE
    document_type = portal.classify_age_proof_document(row[16])
    return {
        "application_no": row[1], "applicant_name": row[2], "mobile_masked": masked_mobile,
        "date_of_birth": row[4].isoformat() if row[4] else None, "age_years": age,
        "age_eligible": age_eligible, "minimum_age": portal.MIN_AGE,
        "age_eligibility_note": "Calculated from the entered date of birth as of today; this checks only the minimum-age rule and is not a full eligibility decision.",
        "gender": row[5], "marital_status": row[6], "husband_name": row[7],
        "village": row[8], "block": row[9], "status": row[12],
        "submitted_at": row[13].isoformat() if row[13] else None,
        "days_waiting": max(0, (datetime.now() - row[13]).days) if row[13] else None,
        "bank_account_masked": masked_bank, "ifsc": row[11],
        "age_proof_uploaded": bool(row[16]),
        "identity_review_required": bool(identity_review and identity_review[0] is None),
        "identity_review_outcome": identity_review[1] if identity_review else None,
        "identity_review_note": (
            "A human must compare the uploaded ID number and photo with the earlier application in the authenticated portal before deciding this case."
            if identity_review and identity_review[0] is None else None
        ),
        "detected_document_type": document_type,
        "document_type_note": "Local OCR category clue only; inspect the original in the authenticated portal. It does not verify document authenticity or prove age.",
        "portal_case_url": f"{public_base}/admin/application/{row[0]}",
        "portal_document_url": f"{public_base}/admin/application/{row[0]}/document" if row[16] else None,
        "document_review_instructions": (
            "Open the document link in a browser signed into the officer portal to inspect the original file. "
            "Document bytes remain in the portal and are not returned to this assistant."
            if row[16] else "No age-proof document is recorded for this application."
        ),
        "audit_history": [{"action": a[0], "actor": _masked_audit_actor(a[1]), "reason": a[2],
                           "at": a[3].isoformat() if a[3] else None} for a in audit],
        "review_expires_in_seconds": REVIEW_TTL,
    }


@server.tool()
def prepare_bulk_decision(application_numbers: list[str], decision: Literal["APPROVE", "REJECT"],
                          reason: str, ctx: Context) -> dict[str, Any]:
    """Prepare an exact, reviewed batch for explicit confirmation in the portal."""
    subject, username = _actor(ctx)
    numbers = [str(number).strip() for number in application_numbers]
    if not 2 <= len(numbers) <= 10:
        _tool_error("BULK_SIZE_INVALID", "Select between 2 and 10 exact application numbers.")
    if len(numbers) != len(set(numbers)):
        _tool_error("DUPLICATE_APPLICATION", "Each application number may appear only once.")
    if any(not re.fullmatch(r"SSP\d{8}", number) for number in numbers):
        _tool_error("VALIDATION_FAILED", "Enter exact application numbers in the portal format.")
    reason = (reason or "").strip()
    if not reason:
        _tool_error("REASON_REQUIRED", "A reason is required and will be recorded for each case.")
    if len(reason) > 500:
        _tool_error("VALIDATION_FAILED", "The shared decision reason must be 500 characters or fewer.")
    now_epoch = time.time()
    not_reviewed = [number for number in numbers
                    if not _REVIEWED.get((subject, number))
                    or _REVIEWED[(subject, number)]["expires"] <= now_epoch]
    if not_reviewed:
        _tool_error("CASE_REVIEW_REQUIRED",
                    "Inspect every selected case first with get_case_for_review.",
                    applications=not_reviewed)

    conn = portal.get_db()
    cur = conn.cursor()
    try:
        portal.ensure_identity_review_tables(cur)
        conn.commit()
        portal.ensure_bulk_decision_table(cur)
        cur.execute("SELECT application_no, block, status FROM applications "
                    "WHERE application_no = ANY(%s)", (numbers,))
        rows = cur.fetchall()
        if len(rows) != len(numbers):
            _tool_error("APPLICATION_NOT_FOUND", "One or more selected applications were not found.")
        by_number = {row[0]: row for row in rows}
        out_of_scope = [number for number in numbers
                        if by_number[number][1] not in ASSIGNED_BLOCKS]
        if out_of_scope:
            _tool_error("BLOCK_OUT_OF_SCOPE", "Some selected applications are outside this officer's assignment.",
                        applications=out_of_scope)
        not_pending = [number for number in numbers if by_number[number][2] != "PENDING"]
        if not_pending:
            _tool_error("NOT_PENDING", "Every selected case must still be pending.",
                        applications=not_pending)
        cur.execute("SELECT application_no FROM applications a "
                    "JOIN application_identity_reviews r ON r.application_id = a.id "
                    "WHERE a.application_no = ANY(%s) AND r.reviewed_at IS NULL",
                    (numbers,))
        identity_review_required = [row[0] for row in cur.fetchall()]
        if identity_review_required:
            _tool_error("IDENTITY_REVIEW_REQUIRED",
                        "A human must compare the uploaded identification numbers and photos in the portal before these cases can be decided.",
                        applications=identity_review_required)

        token = secrets.token_urlsafe(32)
        request_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = portal.now_ist().replace(tzinfo=None)
        expires_at = now + timedelta(minutes=10)
        cur.execute("INSERT INTO officer_bulk_decisions "
                    "(request_hash, officer_username, officer_subject, decision, reason, "
                    "application_numbers, assigned_blocks, created_at, expires_at) "
                    "VALUES (%s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s)",
                    (request_hash, username, subject, decision, reason,
                     json.dumps(numbers), json.dumps(sorted(ASSIGNED_BLOCKS)), now, expires_at))
        conn.commit()
        public_base = os.environ.get("PUBLIC_BASE_URL", ISSUER).rstrip("/")
        return {
            "prepared": True,
            "decision": decision,
            "case_count": len(numbers),
            "application_numbers": numbers,
            "reason_recorded_for_each_case": reason,
            "confirmation_url": f"{public_base}/admin/bulk-decision/{token}",
            "expires_in_seconds": 600,
            "instructions": "No case has been changed. The assigned officer must open the portal link, inspect each case and proof document, check every case, and confirm the batch there. The complete batch is applied atomically or not at all.",
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close(); conn.close()


@server.tool()
def decide_case(application_no: str, decision: Literal["APPROVE", "REJECT"],
                reason: str, ctx: Context) -> dict[str, Any]:
    """Approve or reject a reviewed pending case with a required audit reason."""
    subject, username = _actor(ctx)
    reason = (reason or "").strip()
    if not reason:
        _tool_error("REASON_REQUIRED", "Record the reason for this decision.")
    if len(reason) > 1000:
        _tool_error("VALIDATION_FAILED", "The reason must be 1000 characters or fewer.")
    if not re.fullmatch(r"SSP\d{8}", application_no):
        _tool_error("APPLICATION_NOT_FOUND", "No assigned application with that number was found.")
    review = _REVIEWED.get((subject, application_no))
    if not review or review["expires"] <= time.time():
        _tool_error("CASE_REVIEW_REQUIRED", "Open and review this case before deciding it.")
    status = "APPROVED" if decision == "APPROVE" else "REJECTED"
    conn = portal.get_db(); cur = conn.cursor()
    try:
        cur.execute("SELECT block FROM applications WHERE id = %s AND application_no = %s",
                    (review["id"], application_no))
        row = cur.fetchone()
        if not row or row[0] not in ASSIGNED_BLOCKS:
            conn.rollback()
            _tool_error("APPLICATION_NOT_FOUND", "No assigned application with that number was found.")
        result = portal.decide_pending_application(cur, review["id"], status, username, reason)
        if not result:
            conn.rollback()
            _REVIEWED.pop((subject, application_no), None)
            _tool_error("NOT_PENDING", "Only a pending case can be decided.")
        conn.commit()
        _REVIEWED.pop((subject, application_no), None)
        return {"application_no": result[0], "status": status,
                "decided_at": result[1].isoformat(), "decided_by": username, "reason": reason}
    except portal.IdentityReviewRequired:
        conn.rollback()
        _tool_error("IDENTITY_REVIEW_REQUIRED",
                    "A human must compare the uploaded ID number and photo in the authenticated portal and record that review before deciding this case.")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close(); conn.close()


_resource = urlparse(RESOURCE)
_configured_origins = [value.strip() for value in os.environ.get("MCP_ALLOWED_ORIGINS", "").split(",") if value.strip()]
app = server.streamable_http_app(
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=sorted({ _resource.netloc, "localhost:*", "127.0.0.1:*", "[::1]:*" }),
        allowed_origins=sorted(set(_configured_origins + [f"{_resource.scheme}://{_resource.netloc}",
                                                           "http://localhost:*", "http://127.0.0.1:*", "http://[::1]:*"])),
    ),
)
