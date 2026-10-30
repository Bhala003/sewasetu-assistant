"""Citizen-facing MCP service. Portal functions and PostgreSQL remain authoritative."""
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
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import jwt
from jwt.algorithms import RSAAlgorithm
from mcp.server import MCPServer
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ConfigDict
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route
from mcp.server.transport_security import TransportSecuritySettings

import app as portal
import oauth as portal_oauth


ISSUER = os.environ.get("PORTAL_OAUTH_ISSUER", "http://localhost:8000").rstrip("/")
RESOURCE = os.environ.get("CITIZEN_MCP_PUBLIC_URL", "http://localhost:8001/mcp").rstrip("/")
ALLOWED_BLOCKS = {"Sonari", "Rajapara", "Borgaon"}
MAX_UPLOAD = 5 * 1024 * 1024
TTL_SECONDS = 900
UPLOAD_LINK_TTL_SECONDS = 900
MAX_PENDING = 500
UPLOAD_ROOT = Path(portal.UPLOAD_DIR) / "mcp"


class PortalTokenVerifier(TokenVerifier):
    """Verify portal JWTs against the portal's published key and exact MCP audience."""

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            unverified = jwt.get_unverified_header(token)
            keys = portal_oauth.public_jwks()["keys"]
            jwk = next((key for key in keys if key.get("kid") == unverified.get("kid")), None)
            if not jwk or unverified.get("alg") != "RS256":
                return None
            public_key = RSAAlgorithm.from_jwk(jwk)
            claims = jwt.decode(token, public_key, algorithms=["RS256"],
                                audience=RESOURCE, issuer=ISSUER)
            if claims.get("kind") != "access":
                return None
            scopes = ["citizen"] if claims.get("role") == "citizen" and claims.get("scope") == "citizen" else []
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

# Draft/upload references are random, subject-bound, short-lived and deliberately
# process-local. The compose service runs one worker; restart invalidates drafts.
_LOCK = asyncio.Lock()
_UPLOADS: dict[str, dict[str, Any]] = {}
_DRAFTS: dict[str, dict[str, Any]] = {}
_UPLOAD_TICKETS: dict[str, dict[str, Any]] = {}


def _reference_key(reference: str) -> str:
    return hashlib.sha256(reference.encode("utf-8")).hexdigest()


def _tool_error(code: str, message: str, **details):
    raise ToolError(json.dumps({"code": code, "message": message, **details}, ensure_ascii=False))


class ExplicitConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: bool


class ApplicationFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    applicant_name: str | None = None
    dob: str | None = None
    gender: str | None = None
    marital_status: str | None = None
    husband_name: str | None = None
    village: str | None = None
    block: str | None = None
    bank_account: str | None = None
    ifsc: str | None = None


async def _expiry_cleanup() -> None:
    while True:
        await asyncio.sleep(30)
        async with _LOCK:
            _prune()


@asynccontextmanager
async def _service_lifespan(_server):
    cleanup_task = asyncio.create_task(_expiry_cleanup())
    try:
        yield {}
    finally:
        cleanup_task.cancel()
        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass


server = MCPServer(
    "Sewa Setu Citizen Assistant",
    lifespan=_service_lifespan,
    token_verifier=token_verifier,
    auth=AuthSettings(
        issuer_url=ISSUER,
        resource_server_url=RESOURCE,
        required_scopes=["citizen"],
        validate_token_resource=True,
    ),
)


def _subject(ctx: Context) -> tuple[str, str]:
    access = get_access_token()
    if (not access or "citizen" not in access.scopes
            or (access.claims or {}).get("role") != "citizen"
            or not access.subject or not access.subject.startswith("citizen:")):
        raise PermissionError("Sign in to the citizen account before continuing.")
    return access.subject, access.subject.split(":", 1)[1]


def _active_application_for_mobile(mobile: str):
    conn = portal.get_db()
    cur = conn.cursor()
    try:
        return portal.active_application(cur, mobile)
    finally:
        cur.close()
        conn.close()


def _active_application_error(application):
    application_no, status = application[1], application[2]
    if status == "CORRECTION_REQUIRED":
        _tool_error(
            "CORRECTION_REQUIRED",
            "This mobile already has an application awaiting a document correction. Do not start or submit a new application. Use get_my_application_status for this application, then create_correction_upload_link, check_correction_upload, and submit_application_correction to update the existing application.",
            application_no=application_no,
            status=status,
        )
    _tool_error("DUPLICATE_ACTIVE_APPLICATION",
                "An active application already exists for this mobile number. Check its status instead of creating another application.",
                application_no=application_no, status=status)


def _prune(now: float | None = None) -> None:
    now = now or time.time()
    for ref, item in list(_UPLOADS.items()):
        if item["expires"] <= now:
            _UPLOADS.pop(ref, None)
            if not item.get("used"):
                try:
                    Path(item["path"]).unlink(missing_ok=True)
                except OSError:
                    pass
    for ref, item in list(_DRAFTS.items()):
        if item["expires"] <= now:
            _DRAFTS.pop(ref, None)
    for ref, item in list(_UPLOAD_TICKETS.items()):
        if item["expires"] <= now:
            _UPLOAD_TICKETS.pop(ref, None)


def _bounded_cache(cache: dict, item: dict) -> None:
    if len(cache) >= MAX_PENDING:
        oldest = min(cache, key=lambda key: cache[key]["created"])
        removed = cache.pop(oldest)
        if cache is _UPLOADS and not removed.get("used"):
            try:
                Path(removed["path"]).unlink(missing_ok=True)
            except OSError:
                pass


async def _upload(request: Request) -> JSONResponse:
    origin = request.headers.get("origin")
    if origin:
        origin_host = (urlparse(origin).hostname or "").lower()
        allowed_origins = {item.strip().lower() for item in os.environ.get("MCP_ALLOWED_ORIGINS", "").split(",") if item.strip()}
        if origin.lower() not in allowed_origins and origin_host not in {"localhost", "127.0.0.1", "::1"}:
            return JSONResponse({"error": "origin not allowed"}, status_code=403)
    auth_header = request.headers.get("authorization", "")
    scheme, _, bearer = auth_header.partition(" ")
    access = await token_verifier.verify_token(bearer) if scheme.lower() == "bearer" else None
    if not access or not access.subject:
        return JSONResponse({"error": "unauthorized"}, status_code=401,
                            headers={"WWW-Authenticate": f'Bearer resource_metadata="{RESOURCE.rsplit("/", 1)[0]}/.well-known/oauth-protected-resource/mcp"'})
    if "citizen" not in access.scopes or (access.claims or {}).get("role") != "citizen":
        return JSONResponse({"error": "insufficient_scope"}, status_code=403)

    form = await request.form(max_files=1, max_fields=1, max_part_size=MAX_UPLOAD)
    upload = form.get("file")
    if not upload or not getattr(upload, "filename", None):
        return JSONResponse({"error": "Choose a JPG, PNG, or PDF age-proof file."}, status_code=400)
    suffix = Path(upload.filename).suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png", ".pdf"}:
        return JSONResponse({"error": "The portal accepts JPG, PNG, or PDF files."}, status_code=400)
    content = await upload.read(MAX_UPLOAD + 1)
    if len(content) > MAX_UPLOAD:
        return JSONResponse({"error": "The file must be 5 MB or smaller."}, status_code=413)

    reference, path = _store_upload(content, suffix)
    now = time.time()
    async with _LOCK:
        _prune(now)
        _bounded_cache(_UPLOADS, {"created": now})
        _UPLOADS[_reference_key(reference)] = {
            "subject": access.subject, "path": str(path), "created": now,
            "expires": now + TTL_SECONDS, "used": False,
            "purpose": "new_application",
        }
    return JSONResponse({"age_proof_upload_ref": reference, "expires_in_seconds": TTL_SECONDS})


def _store_upload(content: bytes, suffix: str) -> tuple[str, Path]:
    UPLOAD_ROOT.mkdir(parents=True, exist_ok=True)
    path = UPLOAD_ROOT / (secrets.token_hex(20) + suffix)
    try:
        path.write_bytes(content)
    except OSError:
        path.unlink(missing_ok=True)
        raise
    return secrets.token_urlsafe(32), path


def _upload_form_html(message: str = "") -> str:
    message_html = f'<p role="status">{message}</p>' if message else ""
    return f'''<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Upload age proof — Sewa Setu</title>
<style>
body{{font:18px/1.5 system-ui,sans-serif;color:#142536;max-width:42rem;margin:2rem auto;padding:0 1rem}}
h1{{font-size:1.7rem}}label{{display:block;font-weight:700;margin:1.2rem 0 .5rem}}
input,button{{font:inherit;padding:.7rem;max-width:100%}}button{{background:#124678;color:white;border:0;border-radius:4px;margin-top:1rem}}
.note{{background:#f2f6fa;padding:1rem}}#message{{margin-top:1rem}}
</style>
<main>
<h1>Upload application document</h1>
<p class="note">Choose the requested JPG, PNG, or PDF document up to 5 MB. The file is sent securely to Sewa Setu and is not added to this chat.</p>
{message_html}
<form id="upload-form" method="post" action="/upload-form" enctype="multipart/form-data">
<input type="hidden" name="ticket" id="ticket">
<label for="file">Select age-proof file</label>
<input id="file" name="file" type="file" accept=".jpg,.jpeg,.png,.pdf" required>
<br><button type="submit">Upload document</button>
</form>
<p id="message" aria-live="polite"></p>
<script>
const ticket = location.hash.slice(1);
history.replaceState(null, "", location.pathname);
document.getElementById("ticket").value = ticket;
document.getElementById("upload-form").addEventListener("submit", async (event) => {{
  event.preventDefault();
  const status = document.getElementById("message");
  const button = event.currentTarget.querySelector("button");
  button.disabled = true;
  status.textContent = "Uploading…";
  try {{
    const response = await fetch("/upload-form", {{method: "POST", body: new FormData(event.currentTarget)}});
    const result = await response.json();
    if (!response.ok) throw new Error(result.message || "Upload failed. Return to your assistant and request a new upload link.");
    document.getElementById("upload-form").remove();
    status.textContent = "Upload complete. Return to your assistant; it will check the upload and continue.";
  }} catch (error) {{
    status.textContent = error.message;
    button.disabled = false;
  }}
}});
</script>
</main></html>'''


def _upload_form_response(html: str, status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(html, status_code=status_code, headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    })


def _confirmation_origin() -> str:
    parsed = urlparse(RESOURCE)
    return f"{parsed.scheme}://{parsed.netloc}"


def _confirmation_request_allowed(request: Request) -> bool:
    origin = request.headers.get("origin", "").rstrip("/")
    allowed = {_confirmation_origin()}
    allowed.update(value.strip().rstrip("/") for value in
                   os.environ.get("MCP_ALLOWED_ORIGINS", "").split(",") if value.strip())
    return origin in allowed


def _confirmation_draft(confirmation_id: str) -> dict[str, Any] | None:
    draft = _DRAFTS.get(_reference_key(confirmation_id))
    if not draft or draft["expires"] <= time.time():
        return None
    upload = _UPLOADS.get(_reference_key(draft["upload_ref"]))
    if not upload or upload["subject"] != draft["subject"] or upload["expires"] <= time.time() or upload.get("used"):
        return None
    return draft


def _confirmation_html() -> str:
    return '''<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Confirm pension application — Sewa Setu</title>
<style>
body{font:18px/1.5 system-ui,sans-serif;color:#142536;max-width:48rem;margin:2rem auto;padding:0 1rem}
h1{font-size:1.7rem}.note{background:#f2f6fa;padding:1rem}.summary{border-collapse:collapse;width:100%;margin:1rem 0}
.summary th,.summary td{border:1px solid #9aa9b8;padding:.55rem;text-align:left;overflow-wrap:anywhere}
button{font:inherit;padding:.7rem 1rem;border:0;border-radius:4px;margin:.5rem .5rem .5rem 0}
button[type=submit]{background:#124678;color:white}.cancel{background:#e8edf2;color:#142536}
#message{margin-top:1rem} </style>
<main><h1>Review and confirm this application</h1>
<p class="note">Check each detail carefully. Confirm only if the applicant agrees to submit this application. This confirmation is valid for 15 minutes.</p>
<p id="message" role="status">Loading the application summary…</p>
<table class="summary" id="summary" hidden><tbody></tbody></table>
<button id="read-summary" type="button" hidden>Read this summary aloud</button>
<form id="decision" hidden>
<button type="submit" name="decision" value="confirm">I have reviewed this and confirm submission</button>
<button class="cancel" type="submit" name="decision" value="cancel">Do not submit</button>
</form></main>
<script>
const confirmationId=location.hash.slice(1);
history.replaceState(null,"",location.pathname);
const message=document.getElementById("message");
async function post(path,body){const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});const j=await r.json();if(!r.ok)throw new Error(j.message||"This confirmation link is invalid or expired.");return j;}
function showError(error){message.textContent=error.message;document.getElementById("decision").hidden=true;}
(async()=>{try{
 if(!confirmationId)throw new Error("The confirmation link is incomplete. Return to your assistant and prepare the application again.");
 const result=await post("/confirm-application/summary",{confirmation_id:confirmationId});
 const labels={applicant_name:"Applicant name",date_of_birth:"Date of birth",village:"Village",block:"Block",bank_account_masked:"Bank account",ifsc:"IFSC",age_proof_uploaded:"Age proof uploaded",mobile_masked:"Mobile number"};
 const body=document.querySelector("#summary tbody");
 for(const [key,value] of Object.entries(result.summary)){const row=document.createElement("tr");const heading=document.createElement("th");const cell=document.createElement("td");heading.textContent=labels[key]||key;cell.textContent=String(value);row.append(heading,cell);body.append(row);}
 document.getElementById("summary").hidden=false;document.getElementById("read-summary").hidden=false;document.getElementById("decision").hidden=false;message.textContent="Read the details above. Your application has not been submitted yet.";
}catch(error){showError(error);}})();
document.getElementById("read-summary").addEventListener("click",()=>{if(!("speechSynthesis" in window)){message.textContent="Read the details above or use your device's screen reader. Your application has not been submitted yet.";return;}const text=Array.from(document.querySelectorAll("#summary tr")).map(row=>row.cells[0].textContent+": "+row.cells[1].textContent).join(". ");speechSynthesis.cancel();const utterance=new SpeechSynthesisUtterance(text);utterance.lang="en-IN";speechSynthesis.speak(utterance);});
document.getElementById("decision").addEventListener("submit",async event=>{event.preventDefault();const decision=event.submitter.value;const form=event.currentTarget;form.hidden=true;try{const result=await post("/confirm-application/consent",{confirmation_id:confirmationId,confirm:decision==="confirm"});message.textContent=result.confirmed?"Your confirmation is recorded. Return to your assistant to complete submission.":"You chose not to submit. No application was created.";}catch(error){showError(error);}});
</script></html>'''


async def _confirmation_page(_request: Request) -> HTMLResponse:
    return HTMLResponse(_confirmation_html(), headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    })


async def _confirmation_summary(request: Request) -> JSONResponse:
    if not _confirmation_request_allowed(request):
        return JSONResponse({"message": "This request did not come from the Sewa Setu confirmation page."}, status_code=403)
    try:
        body = await request.json()
        confirmation_id = str(body.get("confirmation_id", ""))
    except Exception:
        return JSONResponse({"message": "The confirmation request could not be read."}, status_code=400)
    draft = _confirmation_draft(confirmation_id)
    if not draft:
        return JSONResponse({"message": "This confirmation link expired or is no longer valid. Return to your assistant and prepare the application again."}, status_code=410)
    if draft.get("consented_at"):
        return JSONResponse({"message": "This application has already been confirmed. Return to your assistant to complete submission."}, status_code=409)
    if draft.get("declined"):
        return JSONResponse({"message": "You chose not to submit this application. Return to your assistant and prepare a new application only if you want to continue."}, status_code=409)
    return JSONResponse({"summary": draft["summary"], "expires_in_seconds": max(0, int(draft["expires"] - time.time()))}, headers={"Cache-Control": "no-store"})


async def _record_confirmation(request: Request) -> JSONResponse:
    if not _confirmation_request_allowed(request):
        return JSONResponse({"message": "This request did not come from the Sewa Setu confirmation page."}, status_code=403)
    try:
        body = await request.json()
        confirmation_id = str(body.get("confirmation_id", ""))
        confirm = body.get("confirm") is True
    except Exception:
        return JSONResponse({"message": "The confirmation response could not be read."}, status_code=400)
    draft = _confirmation_draft(confirmation_id)
    if not draft:
        return JSONResponse({"message": "This confirmation link expired or is no longer valid. Return to your assistant and prepare the application again."}, status_code=410)
    if draft.get("consented_at"):
        return JSONResponse({"message": "This application has already been confirmed."}, status_code=409)
    if draft.get("declined"):
        return JSONResponse({"message": "You chose not to submit this application. No further confirmation is accepted for this draft."}, status_code=409)
    if not confirm:
        draft["declined"] = True
        return JSONResponse({"confirmed": False}, headers={"Cache-Control": "no-store"})
    draft["consented_at"] = time.time()
    return JSONResponse({"confirmed": True}, headers={"Cache-Control": "no-store"})


async def _upload_form_page(_request: Request) -> HTMLResponse:
    return _upload_form_response(_upload_form_html())


async def _release_upload_ticket(key: str, item: dict[str, Any]) -> None:
    async with _LOCK:
        if _UPLOAD_TICKETS.get(key) is item and not item.get("uploaded"):
            item["uploading"] = False


async def _upload_with_ticket(request: Request) -> JSONResponse:
    origin = request.headers.get("origin")
    public_origin = f"{urlparse(RESOURCE).scheme}://{urlparse(RESOURCE).netloc}"
    if origin and origin.rstrip("/") != public_origin.rstrip("/"):
        return JSONResponse({"message": "This upload form must be submitted from its Sewa Setu page."}, status_code=403)
    try:
        form = await request.form(max_files=1, max_fields=2, max_part_size=MAX_UPLOAD)
    except Exception:
        return JSONResponse({"message": "The upload form could not be read. Try again with a JPG, PNG, or PDF up to 5 MB."}, status_code=400)
    ticket = str(form.get("ticket") or "")
    key = _reference_key(ticket) if ticket else ""
    now = time.time()
    async with _LOCK:
        _prune(now)
        item = _UPLOAD_TICKETS.get(key)
        if not item or item["expires"] <= now:
            return JSONResponse({"message": "This upload link has expired. Return to your assistant and request a new one."}, status_code=410)
        if item["uploaded"] or item["uploading"]:
            return JSONResponse({"message": "This upload link has already been used. Return to your assistant."}, status_code=409)
        item["uploading"] = True

    upload = form.get("file")
    if not upload or not getattr(upload, "filename", None):
        await _release_upload_ticket(key, item)
        return JSONResponse({"message": "Choose a JPG, PNG, or PDF age-proof file."}, status_code=400)
    suffix = Path(upload.filename).suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png", ".pdf"}:
        await _release_upload_ticket(key, item)
        return JSONResponse({"message": "The portal accepts JPG, PNG, or PDF files."}, status_code=400)
    try:
        content = await upload.read(MAX_UPLOAD + 1)
    except Exception:
        await _release_upload_ticket(key, item)
        return JSONResponse({"message": "The selected file could not be read. Choose it again and retry."}, status_code=400)
    if len(content) > MAX_UPLOAD:
        await _release_upload_ticket(key, item)
        return JSONResponse({"message": "The file must be 5 MB or smaller."}, status_code=413)
    if not content:
        await _release_upload_ticket(key, item)
        return JSONResponse({"message": "The selected file is empty. Choose another file."}, status_code=400)

    try:
        reference, path = _store_upload(content, suffix)
    except OSError:
        await _release_upload_ticket(key, item)
        return JSONResponse({"message": "The upload could not be saved. Try again or request a new link."}, status_code=500)
    async with _LOCK:
        current = _UPLOAD_TICKETS.get(key)
        if current is not item or item["expires"] <= time.time():
            path.unlink(missing_ok=True)
            return JSONResponse({"message": "This upload link expired. Return to your assistant and request a new one."}, status_code=410)
        _bounded_cache(_UPLOADS, {"created": now})
        _UPLOADS[_reference_key(reference)] = {
            "subject": item["subject"], "path": str(path), "created": now,
            "expires": now + TTL_SECONDS, "used": False,
            "purpose": item.get("purpose", "new_application"),
            "application_id": item.get("application_id"),
            "application_no": item.get("application_no"),
            "ticket_key": key,
        }
        item["upload_ref"] = reference
        item["uploaded"] = True
        item["uploading"] = False
    return JSONResponse({"uploaded": True})


@server.tool()
def get_scheme_information() -> dict[str, Any]:
    """Explain the current old-age pension rules and limits for agent applications."""
    return {
        "scheme_name": "Sewa Setu Old Age Pension Scheme",
        "minimum_age": portal.MIN_AGE,
        "benefit_amount_inr_per_month": 250,
        "sla_days": portal.SLA_DAYS,
        "application_deadline": portal.SCHEME_DEADLINE.isoformat(),
        "supported_blocks": sorted(ALLOWED_BLOCKS),
        "required_fields": ["name", "date of birth", "village", "block", "bank account", "age-proof upload"],
        "residency": "Prototype accepts a declared village in a supported block; formal proof policy is unresolved.",
        "age_proof": "The portal checks that an upload is present and has an accepted file type/size; it does not verify document contents or category.",
        "existing_application": "Before creating a new application, check list_my_applications or get_my_application_status. If status is CORRECTION_REQUIRED, do not create a new application; use create_correction_upload_link, check_correction_upload, and submit_application_correction to update the existing case.",
    }


@server.tool()
async def create_age_proof_upload_link(ctx: Context) -> dict[str, Any]:
    """Create a private, one-use browser upload link for this citizen's age-proof file."""
    subject, mobile = _subject(ctx)
    existing = _active_application_for_mobile(mobile)
    if existing:
        _active_application_error(existing)
    ticket = secrets.token_urlsafe(32)
    now = time.time()
    async with _LOCK:
        _prune(now)
        _bounded_cache(_UPLOAD_TICKETS, {"created": now})
        _UPLOAD_TICKETS[_reference_key(ticket)] = {
            "subject": subject, "created": now,
            "expires": now + UPLOAD_LINK_TTL_SECONDS,
            "uploaded": False, "uploading": False, "upload_ref": None,
            "purpose": "new_application",
        }
    origin = f"{urlparse(RESOURCE).scheme}://{urlparse(RESOURCE).netloc}"
    return {
        "upload_url": f"{origin}/upload-form#{ticket}",
        "ticket_id": ticket,
        "expires_in_seconds": UPLOAD_LINK_TTL_SECONDS,
        "instructions": "Open the link, choose the age-proof file, and upload it. The file is sent directly to Sewa Setu, not placed in this chat. Return here and check the upload before preparing the application.",
    }


@server.tool()
async def check_age_proof_upload(ticket_id: str, ctx: Context) -> dict[str, Any]:
    """Check whether the signed-in citizen's browser upload has completed."""
    subject, _mobile = _subject(ctx)
    key = _reference_key(ticket_id)
    now = time.time()
    async with _LOCK:
        _prune(now)
        item = _UPLOAD_TICKETS.get(key)
        if not item or item["subject"] != subject or item["expires"] <= now or item.get("purpose") != "new_application":
            _tool_error("UPLOAD_LINK_INVALID", "This upload link is missing, expired, or belongs to another sign-in. Request a new one.")
        if not item["uploaded"]:
            return {"uploaded": False, "message": "The file is not uploaded yet. Ask the applicant to open the upload link and submit the file, then check again."}
        reference = item.get("upload_ref")
        upload = _UPLOADS.get(_reference_key(reference or ""))
        if not upload or upload["subject"] != subject or upload["expires"] <= now or upload.get("used"):
            _tool_error("UPLOAD_INVALID", "The age-proof upload expired or was already used. Request a new upload link.")
        return {
            "uploaded": True,
            "age_proof_upload_ref": reference,
            "expires_in_seconds": max(0, int(upload["expires"] - now)),
        }


@server.tool()
async def create_correction_upload_link(application_no: str, ctx: Context) -> dict[str, Any]:
    """Create a one-use upload link bound to this citizen's correction-requested existing case."""
    subject, mobile = _subject(ctx)
    if not re.fullmatch(r"SSP\d{8}", application_no):
        _tool_error("APPLICATION_NOT_FOUND", "No application with that number was found for this sign-in.")
    conn = portal.get_db(); cur = conn.cursor()
    cur.execute("SELECT id, status FROM applications WHERE application_no = %s AND mobile = %s AND block = ANY(%s)",
                (application_no, mobile, sorted(ALLOWED_BLOCKS)))
    row = cur.fetchone(); cur.close(); conn.close()
    if not row:
        _tool_error("APPLICATION_NOT_FOUND", "No application with that number was found for this sign-in.")
    if row[1] != "CORRECTION_REQUIRED":
        _tool_error("CORRECTION_NOT_REQUIRED", "This application is not awaiting a document correction.", status=row[1])
    ticket = secrets.token_urlsafe(32); now = time.time()
    async with _LOCK:
        _prune(now); _bounded_cache(_UPLOAD_TICKETS, {"created": now})
        _UPLOAD_TICKETS[_reference_key(ticket)] = {
            "subject": subject, "created": now, "expires": now + UPLOAD_LINK_TTL_SECONDS,
            "uploaded": False, "uploading": False, "upload_ref": None,
            "purpose": "correction", "application_id": row[0], "application_no": application_no,
        }
    origin = f"{urlparse(RESOURCE).scheme}://{urlparse(RESOURCE).netloc}"
    return {"application_no": application_no, "upload_url": f"{origin}/upload-form#{ticket}",
            "ticket_id": ticket, "expires_in_seconds": UPLOAD_LINK_TTL_SECONDS,
            "instructions": "Open the link and upload the clearer or replacement identification document. It updates this existing application. Return here and call check_correction_upload, then submit_application_correction. Do not create a new application."}


@server.tool()
async def check_correction_upload(application_no: str, ticket_id: str, ctx: Context) -> dict[str, Any]:
    """Check a replacement document upload for the authenticated citizen's existing case."""
    subject, mobile = _subject(ctx)
    if not re.fullmatch(r"SSP\d{8}", application_no):
        _tool_error("APPLICATION_NOT_FOUND", "No application with that number was found for this sign-in.")
    conn = portal.get_db(); cur = conn.cursor()
    cur.execute("SELECT id, status FROM applications WHERE application_no = %s AND mobile = %s AND block = ANY(%s)",
                (application_no, mobile, sorted(ALLOWED_BLOCKS)))
    row = cur.fetchone(); cur.close(); conn.close()
    if not row:
        _tool_error("APPLICATION_NOT_FOUND", "No application with that number was found for this sign-in.")
    if row[1] != "CORRECTION_REQUIRED":
        _tool_error("CORRECTION_NOT_REQUIRED", "This application is no longer awaiting a document correction.", status=row[1])
    key = _reference_key(ticket_id); now = time.time()
    async with _LOCK:
        _prune(now); item = _UPLOAD_TICKETS.get(key)
        if (not item or item["subject"] != subject or item["expires"] <= now
                or item.get("purpose") != "correction" or item.get("application_id") != row[0]):
            _tool_error("UPLOAD_LINK_INVALID", "This correction upload link is missing, expired, or belongs to another application. Request a new link.")
        if not item["uploaded"]:
            return {"uploaded": False, "application_no": application_no,
                    "message": "The applicant has not uploaded the replacement document yet."}
        reference = item.get("upload_ref")
        upload = _UPLOADS.get(_reference_key(reference or ""))
        if (not upload or upload["subject"] != subject or upload.get("purpose") != "correction"
                or upload.get("application_id") != row[0] or upload["expires"] <= now or upload.get("used")):
            _tool_error("UPLOAD_INVALID", "The correction upload expired or was already used. Request a new upload link.")
        return {"uploaded": True, "application_no": application_no, "correction_upload_ref": reference,
                "expires_in_seconds": max(0, int(upload["expires"] - now))}


@server.tool()
async def submit_application_correction(application_no: str, correction_upload_ref: str,
                                        ctx: Context, remark: str = "") -> dict[str, Any]:
    """Replace the document on an owned CORRECTION_REQUIRED case; never creates a new application."""
    subject, mobile = _subject(ctx)
    if not re.fullmatch(r"SSP\d{8}", application_no):
        _tool_error("APPLICATION_NOT_FOUND", "No application with that number was found for this sign-in.")
    if len(remark or "") > 1000:
        _tool_error("INVALID_REMARK", "A remark must be 1,000 characters or fewer.")
    upload = _UPLOADS.get(_reference_key(correction_upload_ref))
    if (not upload or upload.get("subject") != subject or upload.get("purpose") != "correction"
            or upload.get("application_no") != application_no or upload.get("used")
            or upload.get("expires", 0) <= time.time()):
        _tool_error("UPLOAD_INVALID", "This correction upload is missing, expired, already used, or belongs to another application.")
    conn = portal.get_db(); cur = conn.cursor()
    try:
        cur.execute("SELECT id FROM applications WHERE application_no = %s AND mobile = %s AND block = ANY(%s)",
                    (application_no, mobile, sorted(ALLOWED_BLOCKS)))
        row = cur.fetchone()
        if not row or row[0] != upload.get("application_id"):
            conn.rollback()
            _tool_error("APPLICATION_NOT_FOUND", "No application with that number was found for this sign-in.")
        try:
            result_no = portal.resubmit_application_document(cur, row[0], mobile, upload["path"], remark)
        except portal.CorrectionNotRequired:
            conn.rollback()
            _tool_error("CORRECTION_NOT_REQUIRED", "This application is no longer awaiting a document correction.")
        except portal.CorrectionApplicationNotFound:
            conn.rollback()
            _tool_error("APPLICATION_NOT_FOUND", "No application with that number was found for this sign-in.")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close(); conn.close()
    upload["used"] = True
    if upload.get("ticket_key"):
        _UPLOAD_TICKETS.pop(upload["ticket_key"], None)
    portal.send_sms(mobile, "Sewa Setu: replacement document received for application %s. Track it at the status portal." % result_no)
    return {"application_no": result_no, "status": "PENDING", "updated_existing_application": True,
            "message": "Replacement document added to the existing application. No new application was created."}


@server.tool()
async def prepare_application(application: ApplicationFields, age_proof_upload_ref: str,
                              ctx: Context) -> dict[str, Any]:
    """Validate a draft with portal rules and return a summary for applicant confirmation."""
    subject, mobile = _subject(ctx)
    application = application.model_dump(exclude_none=True)
    if application.get("block") not in ALLOWED_BLOCKS:
        _tool_error("BLOCK_OUT_OF_SCOPE", "Applications through the assistant are available only in Sonari, Rajapara, and Borgaon.")
    now = time.time()
    with_upload = _UPLOADS.get(_reference_key(age_proof_upload_ref))
    if not with_upload or with_upload["subject"] != subject or with_upload["expires"] <= now or with_upload.get("used"):
        _tool_error("UPLOAD_INVALID", "Upload the age-proof document again; this upload reference is missing, expired, or belongs to another sign-in.")
    errors, cleaned = portal.validate_application(application, with_upload["path"])
    if errors:
        _tool_error("VALIDATION_FAILED", "The portal's shared validation found fields to correct.", field_errors=errors)
    existing = _active_application_for_mobile(mobile)
    if existing:
        _active_application_error(existing)
    summary = {
        "applicant_name": cleaned["applicant_name"],
        "date_of_birth": cleaned["dob"].strftime("%d/%m/%Y"),
        "village": cleaned["village"],
        "block": cleaned["block"],
        "bank_account_masked": "••••" + cleaned["bank_account"][-4:],
        "ifsc": cleaned["ifsc"],
        "age_proof_uploaded": True,
        "mobile_masked": "••••" + mobile[-4:],
    }
    ref = secrets.token_urlsafe(32)
    async with _LOCK:
        _prune(now)
        _bounded_cache(_DRAFTS, {"created": now})
        _DRAFTS[_reference_key(ref)] = {"created": now, "expires": now + TTL_SECONDS,
                        "subject": subject, "mobile": mobile,
                        "application": application, "upload_ref": age_proof_upload_ref,
                        "summary": summary, "consented_at": None, "declined": False}
    origin = _confirmation_origin()
    confirmation_url = f"{origin}/confirm-application#{ref}"
    return {
        "valid": True,
        "confirmation_id": ref,
        "confirmation_url": confirmation_url,
        "confirmation_instructions": "Before calling submit_application, open the confirmation_url for the applicant. Read the exact summary aloud when helpful and have the applicant review it and choose either confirm or do not submit. Only the applicant's click on the confirmation page authorizes submission. Then call submit_application with this confirmation_id.",
        "expires_in_seconds": TTL_SECONDS,
        "summary": summary,
    }


@server.tool()
async def submit_application(
    confirmation_id: str,
    ctx: Context,
) -> dict[str, Any]:
    """Submit a prepared application only after the applicant confirms its summary on the Sewa Setu page."""
    subject, mobile = _subject(ctx)
    draft_key = _reference_key(confirmation_id)
    draft = _DRAFTS.get(draft_key)
    if not draft or draft["subject"] != subject or draft["expires"] <= time.time():
        _tool_error("CONFIRMATION_EXPIRED", "Prepare the application again; this confirmation has expired or was already used.")
    upload = _UPLOADS.get(_reference_key(draft["upload_ref"]))
    if not upload or upload["subject"] != subject or upload["expires"] <= time.time() or upload.get("used"):
        _tool_error("UPLOAD_INVALID", "Upload the age-proof document again before submitting.")
    if draft.get("declined"):
        _tool_error("CONFIRMATION_DECLINED", "The applicant chose not to submit. No application was created. Prepare a new application only if the applicant asks to continue.")
    if not draft.get("consented_at"):
        origin = _confirmation_origin()
        _tool_error(
            "CONFIRMATION_REQUIRED",
            "No application was submitted. The applicant must review and confirm the exact summary on the Sewa Setu confirmation page, then ask the assistant to retry.",
            confirmation_url=f"{origin}/confirm-application#{confirmation_id}",
        )
    if (draft["expires"] <= time.time() or _DRAFTS.get(draft_key) is not draft
            or upload["expires"] <= time.time()
            or _UPLOADS.get(_reference_key(draft["upload_ref"])) is not upload):
        _tool_error("CONFIRMATION_EXPIRED", "The confirmation or upload expired while waiting. Prepare the application again.")
    errors, cleaned = portal.validate_application(draft["application"], upload["path"])
    if errors:
        _tool_error("VALIDATION_FAILED", "The portal's shared validation found fields to correct.", field_errors=errors)
    conn = portal.get_db()
    cur = conn.cursor()
    try:
        app_id, app_no, _identity_review_required = portal.submit_application(cur, mobile, cleaned)
        conn.commit()
    except portal.ActiveApplicationExists as duplicate:
        conn.rollback()
        existing = duplicate.application
        _active_application_error(existing)
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()
    _DRAFTS.pop(draft_key, None)
    upload["used"] = True
    portal.send_sms(mobile, "Sewa Setu: application %s received. Track it at the status portal." % app_no)
    return {"application_no": app_no, "status": "PENDING",
            "submitted_at": datetime.now().isoformat(timespec="seconds")}


@server.tool()
def list_my_applications(ctx: Context, page_size: int = 20, cursor: str = "") -> dict[str, Any]:
    """List this signed-in citizen's applications, without bank or document data."""
    subject, mobile = _subject(ctx)
    page_size = max(1, min(int(page_size), 50))
    try:
        if cursor:
            decoded = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode("ascii")
            offset = int(decoded)
        else:
            offset = 0
        if offset < 0 or offset > 100000:
            raise ValueError
    except (ValueError, binascii.Error, UnicodeDecodeError):
        _tool_error("INVALID_CURSOR", "Refresh the application list and try again.")
    conn = portal.get_db(); cur = conn.cursor()
    cur.execute("SELECT application_no, block, status, submitted_at, decided_at FROM applications "
                "WHERE mobile = %s AND block = ANY(%s) ORDER BY submitted_at DESC LIMIT %s OFFSET %s",
                (mobile, sorted(ALLOWED_BLOCKS), page_size + 1, offset))
    rows = cur.fetchall(); cur.close(); conn.close()
    more = len(rows) > page_size
    rows = rows[:page_size]
    return {"applications": [{"application_no": r[0], "block": r[1], "status": r[2],
                               "submitted_at": r[3].isoformat() if r[3] else None,
                               "decided_at": r[4].isoformat() if r[4] else None,
                               "next_action": ("Use create_correction_upload_link, check_correction_upload, and submit_application_correction to update this existing application; do not create another." if r[2] == "CORRECTION_REQUIRED" else None)} for r in rows],
            "next_cursor": base64.urlsafe_b64encode(str(offset + page_size).encode("ascii")).decode("ascii").rstrip("=") if more else None}


@server.tool()
def get_my_application_status(application_no: str, ctx: Context) -> dict[str, Any]:
    """Check an application only when it belongs to the signed-in citizen."""
    _, mobile = _subject(ctx)
    if not re.fullmatch(r"SSP\d{8}", application_no):
        _tool_error("APPLICATION_NOT_FOUND", "No application with that number was found for this sign-in.")
    conn = portal.get_db(); cur = conn.cursor()
    cur.execute("SELECT application_no, applicant_name, village, block, status, submitted_at, decided_at "
                "FROM applications WHERE application_no = %s AND mobile = %s AND block = ANY(%s)",
                (application_no, mobile, sorted(ALLOWED_BLOCKS)))
    row = cur.fetchone()
    if row:
        cur.execute("SELECT action, note, at FROM audit_log WHERE application_id = "
                    "(SELECT id FROM applications WHERE application_no = %s) "
                    "AND action IN ('APPROVED','REJECTED','DEEMED_APPROVED') ORDER BY at DESC LIMIT 1", (application_no,))
        decision = cur.fetchone()
        cur.execute("SELECT author_role, message, created_at FROM application_remarks "
                    "WHERE application_id = (SELECT id FROM applications WHERE application_no = %s) "
                    "ORDER BY created_at ASC LIMIT 100", (application_no,))
        remarks = cur.fetchall()
    else:
        decision = None
        remarks = []
    cur.close(); conn.close()
    if not row:
        _tool_error("APPLICATION_NOT_FOUND", "No application with that number was found for this sign-in.")
    return {"application_no": row[0], "applicant_name": row[1], "village": row[2], "block": row[3],
            "status": row[4], "submitted_at": row[5].isoformat() if row[5] else None,
            "decided_at": row[6].isoformat() if row[6] else None,
            "decision_note": decision[1] if decision else None,
            "remarks": [{"author": r[0], "message": r[1], "created_at": r[2].isoformat() if r[2] else None} for r in remarks],
            "next_action": ("This application needs a replacement document. Do not start another application. Use create_correction_upload_link, check_correction_upload, then submit_application_correction." if row[4] == "CORRECTION_REQUIRED" else None)}


@server.tool()
async def withdraw_my_application(application_no: str, ctx: Context) -> dict[str, Any]:
    """Withdraw this citizen's pending application after their explicit confirmation."""
    _, mobile = _subject(ctx)
    if not re.fullmatch(r"SSP\d{8}", application_no):
        _tool_error("APPLICATION_NOT_FOUND", "No pending application with that number was found for this sign-in.")
    conn = portal.get_db(); cur = conn.cursor()
    try:
        cur.execute("SELECT id, status FROM applications WHERE application_no = %s AND mobile = %s AND block = ANY(%s)",
                    (application_no, mobile, sorted(ALLOWED_BLOCKS)))
        selected = cur.fetchone()
        if selected:
            app_id, status = selected
    finally:
        cur.close(); conn.close()
    if not selected:
        _tool_error("APPLICATION_NOT_FOUND", "No pending application with that number was found for this sign-in.")
    if status != "PENDING":
        _tool_error("NOT_PENDING", "Only a pending application can be withdrawn.")
    try:
        confirmation = await ctx.elicit(
            f"Confirm withdrawal of application {application_no}, currently {status}? "
            "Selecting Confirm withdraws it so a fresh application may be submitted.",
            ExplicitConfirmation,
        )
    except Exception:
        _tool_error("CONFIRMATION_REQUIRED", "This client cannot show the required confirmation prompt. No change was made.")
    if confirmation.action != "accept" or not confirmation.data or confirmation.data.confirm is not True:
        _tool_error("CONFIRMATION_REQUIRED", "The applicant did not confirm. No change was made.")
    conn = portal.get_db(); cur = conn.cursor()
    try:
        withdrawn_no = portal.withdraw_pending_application(cur, app_id, mobile)
        if not withdrawn_no:
            conn.rollback()
            _tool_error("NOT_PENDING", "Only a pending application can be withdrawn.")
        conn.commit()
        return {"application_no": withdrawn_no, "status": "WITHDRAWN"}
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close(); conn.close()


_resource = urlparse(RESOURCE)
_configured_origins = [value.strip() for value in os.environ.get("MCP_ALLOWED_ORIGINS", "").split(",") if value.strip()]
_transport_origins = sorted(set(_configured_origins + [
    f"{_resource.scheme}://{_resource.netloc}",
    "http://localhost:*", "http://127.0.0.1:*", "http://[::1]:*",
]))
_transport_hosts = sorted(set([
    _resource.netloc, "localhost:*", "127.0.0.1:*", "[::1]:*",
]))
app = server.streamable_http_app(
    stateless_http=True,
    json_response=True,
    max_request_body_size=MAX_UPLOAD + 256 * 1024,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=_transport_hosts,
        allowed_origins=_transport_origins,
    ),
)
app.router.routes.extend([
    Route("/upload", _upload, methods=["POST"]),
    Route("/upload-form", _upload_form_page, methods=["GET"]),
    Route("/upload-form", _upload_with_ticket, methods=["POST"]),
    Route("/confirm-application", _confirmation_page, methods=["GET"]),
    Route("/confirm-application/summary", _confirmation_summary, methods=["POST"]),
    Route("/confirm-application/consent", _record_confirmation, methods=["POST"]),
])
