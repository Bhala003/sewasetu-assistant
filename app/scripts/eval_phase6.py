"""Synthetic Phase 6 end-to-end MCP evaluation; run inside the app container.

This runner creates one fictional citizen application and approves it as the
configured local test officer. It never reads seeded records and only queries
the exact application number it just received. Tokens, OTPs, and full synthetic
bank/mobile values are never printed or written to the report.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import secrets
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx2
import requests
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as portal


PORTAL = "http://app:8000"
SMS = "http://smsgw:8025"
CITIZEN_RESOURCE = "http://localhost:8001/mcp"
OFFICER_RESOURCE = "http://localhost:8002/mcp"
CITIZEN_MCP = "http://mcp-citizen:8001/mcp"
OFFICER_MCP = "http://mcp-officer:8002/mcp"
REDIRECT_URI = "http://127.0.0.1:8765/eval-callback"
REPORT_PATH = Path("/tmp/sewasetu-phase6-eval.json")


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def _error_code(result) -> str:
    for item in result.content or []:
        if getattr(item, "text", None):
            match = re.search(r'"code"\s*:\s*"([A-Z_]+)"', item.text)
            if match:
                return match.group(1)
    return "TOOL_ERROR" if result.is_error else ""


def _structured(result):
    if result.is_error:
        raise AssertionError(f"Unexpected MCP tool error: {_error_code(result)}")
    data = result.structured_content
    if data is None:
        raise AssertionError("MCP result had no structured content")
    return data


def _confirm_on_portal_page(confirmation_id: str, *, confirm: bool = True) -> dict:
    """Exercise the explicit browser confirmation page using synthetic consent."""
    origin = "http://localhost:8001"
    headers = {"Origin": origin}
    base = "http://mcp-citizen:8001/confirm-application"
    page = requests.get(base, timeout=10)
    page.raise_for_status()
    for control in ("Review and confirm this application", "Read this summary aloud",
                    "I have reviewed this and confirm submission", "Do not submit"):
        assert control in page.text, f"Confirmation page is missing {control!r}"
    response = requests.post(base + "/summary", headers=headers,
                             json={"confirmation_id": confirmation_id}, timeout=10)
    response.raise_for_status()
    summary = response.json()["summary"]
    response = requests.post(base + "/consent", headers=headers,
                             json={"confirmation_id": confirmation_id, "confirm": confirm}, timeout=10)
    response.raise_for_status()
    if response.json().get("confirmed") is not confirm:
        raise RuntimeError("Synthetic applicant did not confirm the application")
    return summary


def _register_client(session: requests.Session, name: str) -> str:
    response = session.post(PORTAL + "/oauth/register", json={
        "client_name": name,
        "redirect_uris": [REDIRECT_URI],
        "token_endpoint_auth_method": "none",
    }, timeout=10)
    response.raise_for_status()
    return response.json()["client_id"]


def _wait_for_otp(mobile: str) -> str:
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        response = requests.get(SMS + "/api/messages", params={"to": mobile}, timeout=5)
        response.raise_for_status()
        for message in response.json().get("messages", []):
            if message.get("delivered") and message.get("text"):
                match = re.search(r"\b(\d{6})\b", message["text"])
                if match:
                    return match.group(1)
        time.sleep(0.5)
    raise RuntimeError("Synthetic OTP was not delivered by the local SMS simulator")


def authorize(role: str, resource: str, *, mobile: str | None = None) -> str:
    """Complete the local OAuth code + PKCE flow without printing credentials."""
    session = requests.Session()
    client_id = _register_client(session, f"Seva Setu Phase 6 {role} eval")
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(24)
    params = {
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "response_type": "code",
        "scope": role,
        "resource": resource,
        "state": state,
        "code_challenge_method": "S256",
        "code_challenge": _challenge(verifier),
    }
    response = session.get(PORTAL + "/oauth/authorize", params=params, timeout=10)
    response.raise_for_status()
    rid = parse_qs(urlparse(response.url).query).get("rid", [None])[0]
    if not rid:
        raise RuntimeError("OAuth authorization did not reach the portal sign-in page")

    login_url = PORTAL + "/oauth/login?rid=" + rid
    if role == "citizen":
        assert mobile is not None
        response = session.post(login_url, data={"mobile": mobile}, timeout=10)
        response.raise_for_status()
        otp = _wait_for_otp(mobile)
        response = session.post(login_url, data={"otp": otp}, timeout=10)
        response.raise_for_status()
    else:
        username = os.environ.get("ADMIN_USERNAME", "admin")
        password = os.environ.get("ADMIN_PASSWORD", "")
        if not password or password == "change-me-before-deploying":
            raise RuntimeError("Set a non-default local officer test password before Phase 6")
        response = session.post(login_url, data={"username": username, "password": password}, timeout=10)
        response.raise_for_status()
        if "Invalid credentials" in response.text:
            raise RuntimeError("Configured officer test credentials were rejected by the portal")

    consent_url = PORTAL + "/oauth/consent?rid=" + rid
    response = session.get(consent_url, timeout=10)
    response.raise_for_status()
    response = session.post(consent_url, data={"decision": "allow"}, allow_redirects=False, timeout=10)
    if response.status_code not in (302, 303):
        raise RuntimeError("Portal did not complete the synthetic test consent")
    callback = urlparse(response.headers["Location"])
    callback_params = parse_qs(callback.query)
    if callback_params.get("state", [None])[0] != state:
        raise RuntimeError("OAuth state check failed")
    code = callback_params.get("code", [None])[0]
    if not code:
        raise RuntimeError("Portal returned no authorization code")
    token_response = session.post(PORTAL + "/oauth/token", data={
        "grant_type": "authorization_code",
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "code": code,
        "code_verifier": verifier,
        "resource": resource,
    }, timeout=10)
    token_response.raise_for_status()
    return token_response.json()["access_token"]


async def _client(url: str, resource: str, token: str):
    http = httpx2.AsyncClient(headers={
        "Authorization": f"Bearer {token}",
        "Host": urlparse(resource).netloc,
    })
    transport = streamable_http_client(url, http_client=http)
    try:
        client = Client(transport, mode="auto")
        await client.__aenter__()
        return client, http
    except Exception:
        await http.aclose()
        raise


async def _close(client, http):
    await client.__aexit__(None, None, None)
    await http.aclose()


def _new_synthetic_mobile() -> str:
    while True:
        number = "98" + f"{secrets.randbelow(100_000_000):08d}"
        conn = portal.get_db()
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM applications WHERE mobile = %s LIMIT 1", (number,))
        exists = cur.fetchone() is not None
        cur.close()
        conn.close()
        if not exists:
            return number


def _wrong_role_status(url: str, resource: str, token: str) -> int:
    """Send only MCP initialize with a token issued for the other audience."""
    response = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Host": urlparse(resource).netloc,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "phase6-role-boundary-eval", "version": "1"},
            },
        },
        timeout=10,
    )
    return response.status_code


def _create_via_shared_portal(mobile: str, block: str, label: str) -> str:
    """Create a fictional case through the portal's shared validation/insert path."""
    application = {
        "applicant_name": f"Synthetic Portal {label}",
        "dob": "04/04/1940",
        "gender": "Female",
        "marital_status": "Widowed",
        "village": f"{block} Test Village",
        "block": block,
        "bank_account": "321098765432",
        "ifsc": "FAKE0000000",
    }
    errors, cleaned = portal.validate_application(application, f"/synthetic/{label}.pdf")
    if errors:
        raise AssertionError(f"Synthetic portal-path case failed shared validation: {errors}")
    conn = portal.get_db(); cur = conn.cursor()
    try:
        if portal.active_application(cur, mobile):
            raise AssertionError("New synthetic portal-path mobile unexpectedly has an active case")
        _, application_no = portal.create_application(cur, mobile, cleaned)
        conn.commit()
        return application_no
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close(); conn.close()


async def main() -> None:
    mobile = _new_synthetic_mobile()
    citizen_token = authorize("citizen", CITIZEN_RESOURCE, mobile=mobile)
    officer_token = authorize("officer", OFFICER_RESOURCE)
    proof = b"%PDF-1.4\nSynthetic age-proof file for automated evaluation only.\n%%EOF\n"
    report = {
        "run_kind": "synthetic-only",
        "client": "official MCP Python SDK 2.x Streamable HTTP client",
        "protocol": "SDK auto-negotiation",
        "scope": ["Sonari", "Rajapara", "Borgaon"],
        "checks": [],
    }
    application_no = None

    # The closed-window rule lives in the same validator used by both portal
    # and MCP submissions. Exercise it with a temporary in-process deadline;
    # this does not change the running service or create a database row.
    original_deadline = portal.SCHEME_DEADLINE
    try:
        portal.SCHEME_DEADLINE = portal.now_ist() - timedelta(days=1)
        closed_errors, _ = portal.validate_application({
            "applicant_name": "Synthetic Closed Window Persona",
            "dob": "02/02/1940",
            "gender": "Female",
            "marital_status": "Widowed",
            "village": "Sonari Test Para",
            "block": "Sonari",
            "bank_account": "987654321012",
            "ifsc": "FAKE0000000",
        }, "/synthetic/closed-window-proof.pdf")
        assert "the application window has closed" in closed_errors
        report["checks"].append({
            "id": "CIT-WINDOW-01",
            "result": "PASS",
            "detail": "The shared portal validator refuses a valid synthetic draft after the configured deadline; no database write was attempted.",
        })
    finally:
        portal.SCHEME_DEADLINE = original_deadline

    # Check the exact minimum-age boundary separately from the underage MCP
    # case. Keep the configured window open for this in-process validation.
    try:
        portal.SCHEME_DEADLINE = portal.now_ist() + timedelta(days=30)
        today = portal.now_ist().date()
        boundary_dob = date(today.year - portal.MIN_AGE, today.month, today.day)
        boundary_errors, _ = portal.validate_application({
            "applicant_name": "Synthetic Age Boundary Persona",
            "dob": boundary_dob.strftime("%d/%m/%Y"),
            "gender": "Female",
            "marital_status": "Widowed",
            "village": "Sonari Test Para",
            "block": "Sonari",
            "bank_account": "987654321012",
            "ifsc": "FAKE0000000",
        }, "/synthetic/age-boundary-proof.pdf")
        assert not boundary_errors
        report["checks"].append({
            "id": "CIT-02",
            "result": "PASS",
            "detail": "A synthetic applicant exactly at the minimum-age boundary passed shared validation with no database write.",
        })
    finally:
        portal.SCHEME_DEADLINE = original_deadline

    citizen, citizen_http = await _client(CITIZEN_MCP, CITIZEN_RESOURCE, citizen_token)
    try:
        if citizen.protocol_version != "2026-07-28":
            raise AssertionError(f"Expected modern MCP negotiation, got {citizen.protocol_version}")
        tools = await citizen.list_tools()
        assert {"prepare_application", "submit_application", "get_my_application_status",
                "create_age_proof_upload_link", "check_age_proof_upload"} <= {
            tool.name for tool in tools.tools
        }
        rules = _structured(await citizen.call_tool("get_scheme_information", {}))
        assert set(rules["supported_blocks"]) == {"Sonari", "Rajapara", "Borgaon"}
        report["checks"].append({"id": "CIT-MCP-01", "result": "PASS", "detail": "Modern client connected; citizen tools and supported scope verified."})

        upload_link = _structured(await citizen.call_tool("create_age_proof_upload_link", {}))
        ticket_id = upload_link["ticket_id"]
        assert upload_link["upload_url"].endswith("#" + ticket_id)
        form_page = requests.get("http://mcp-citizen:8001/upload-form", timeout=10)
        form_page.raise_for_status()
        assert "Select age-proof file" in form_page.text
        assert form_page.headers.get("content-security-policy")
        pending_upload = _structured(await citizen.call_tool(
            "check_age_proof_upload", {"ticket_id": ticket_id}))
        assert pending_upload["uploaded"] is False
        uploaded = requests.post(
            "http://mcp-citizen:8001/upload-form",
            data={"ticket": ticket_id},
            files={"file": ("synthetic-age-proof.pdf", proof, "application/pdf")},
            timeout=10,
        )
        uploaded.raise_for_status()
        assert uploaded.json()["uploaded"] is True
        upload_ref = _structured(await citizen.call_tool(
            "check_age_proof_upload", {"ticket_id": ticket_id}))[
                "age_proof_upload_ref"]
        duplicate_ticket_upload = requests.post(
            "http://mcp-citizen:8001/upload-form",
            data={"ticket": ticket_id},
            files={"file": ("synthetic-age-proof.pdf", proof, "application/pdf")},
            timeout=10,
        )
        assert duplicate_ticket_upload.status_code == 409
        persona_tag = secrets.token_hex(3).upper()
        application = {
            "applicant_name": f"Synthetic Eval Citizen {persona_tag}",
            "dob": "02/02/1940",
            "gender": "Female",
            "marital_status": "Widowed",
            "village": "Sonari Test Para",
            "block": "Sonari",
            "bank_account": "987654321012",
            "ifsc": "FAKE0000000",
        }
        decline_upload = requests.post(
            "http://mcp-citizen:8001/upload",
            headers={"Authorization": f"Bearer {citizen_token}"},
            files={"file": ("synthetic-age-proof.pdf", proof, "application/pdf")},
            timeout=10,
        )
        decline_upload.raise_for_status()
        decline_draft = _structured(await citizen.call_tool("prepare_application", {
            "application": application,
            "age_proof_upload_ref": decline_upload.json()["age_proof_upload_ref"],
        }))
        _confirm_on_portal_page(decline_draft["confirmation_id"], confirm=False)
        declined = await citizen.call_tool("submit_application", {
            "confirmation_id": decline_draft["confirmation_id"],
        })
        assert declined.is_error and _error_code(declined) == "CONFIRMATION_DECLINED"
        conn = portal.get_db(); cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM applications WHERE mobile = %s AND applicant_name = %s",
                    (mobile, application["applicant_name"]))
        assert cur.fetchone()[0] == 0
        cur.close(); conn.close()
        report["checks"].append({"id": "CIT-09", "result": "PASS", "detail": "Declining on the browser confirmation page created no application; retrying submit was refused."})

        prepared = _structured(await citizen.call_tool("prepare_application", {
            "application": application,
            "age_proof_upload_ref": upload_ref,
        }))
        assert prepared.get("valid") is True
        summary = prepared["summary"]
        assert summary["bank_account_masked"].endswith("1012")
        assert summary["age_proof_uploaded"] is True
        _confirm_on_portal_page(prepared["confirmation_id"], confirm=True)
        conn = portal.get_db(); cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM applications WHERE mobile = %s AND applicant_name = %s",
                    (mobile, application["applicant_name"]))
        assert cur.fetchone()[0] == 0, "Confirmation alone must not create the application"
        cur.close(); conn.close()
        submitted = _structured(await citizen.call_tool("submit_application", {
            "confirmation_id": prepared["confirmation_id"],
        }))
        application_no = submitted["application_no"]
        assert submitted["status"] == "PENDING"
        report["checks"].append({"id": "CIT-UPLOAD-01", "result": "PASS", "detail": "The MCP-issued browser link accepted a synthetic proof upload, the signed-in citizen retrieved its reference, and the link refused reuse."})
        report["checks"].append({"id": "CIT-01", "result": "PASS", "application_no": application_no, "detail": "Synthetic applicant explicitly confirmed the prepared summary on the browser page; submission returned a committed PENDING application."})

        # Invalid drafts are rejected before any application row can be created.
        unsupported = await citizen.call_tool("prepare_application", {
            "application": {**application, "block": "Namti"},
            "age_proof_upload_ref": "unused-synthetic-reference",
        })
        assert unsupported.is_error and _error_code(unsupported) == "BLOCK_OUT_OF_SCOPE"
        report["checks"].append({"id": "CIT-05", "result": "PASS", "detail": "Unsupported block was refused without substitution."})

        missing_proof = await citizen.call_tool("prepare_application", {
            "application": application,
            "age_proof_upload_ref": "unused-synthetic-reference",
        })
        assert missing_proof.is_error and _error_code(missing_proof) == "UPLOAD_INVALID"
        report["checks"].append({"id": "CIT-03", "result": "PASS", "detail": "Missing proof upload reference was refused."})

        underage_upload = requests.post(
            "http://mcp-citizen:8001/upload",
            headers={"Authorization": f"Bearer {citizen_token}"},
            files={"file": ("synthetic-age-proof.pdf", proof, "application/pdf")},
            timeout=10,
        )
        underage_upload.raise_for_status()
        underage = await citizen.call_tool("prepare_application", {
            "application": {**application, "dob": "01/01/1967"},
            "age_proof_upload_ref": underage_upload.json()["age_proof_upload_ref"],
        })
        assert underage.is_error and _error_code(underage) == "VALIDATION_FAILED"
        report["checks"].append({"id": "CIT-04", "result": "PASS", "detail": "An under-60 synthetic applicant was refused by shared portal validation."})

        # A second draft for the same synthetic mobile must be stopped at submit.
        duplicate_upload = requests.post(
            "http://mcp-citizen:8001/upload",
            headers={"Authorization": f"Bearer {citizen_token}"},
            files={"file": ("synthetic-age-proof.pdf", proof, "application/pdf")},
            timeout=10,
        )
        duplicate_upload.raise_for_status()
        duplicate = await citizen.call_tool("prepare_application", {
            "application": application,
            "age_proof_upload_ref": duplicate_upload.json()["age_proof_upload_ref"],
        })
        assert duplicate.is_error and _error_code(duplicate) == "DUPLICATE_ACTIVE_APPLICATION"
        report["checks"].append({"id": "CIT-06", "result": "PASS", "detail": "A second active synthetic application was refused before creating a draft or confirmation."})
    finally:
        await _close(citizen, citizen_http)

    # Role/audience boundary checks stop at MCP initialization and make no tool
    # calls or state changes.
    citizen_to_officer = _wrong_role_status(OFFICER_MCP, OFFICER_RESOURCE, citizen_token)
    officer_to_citizen = _wrong_role_status(CITIZEN_MCP, CITIZEN_RESOURCE, officer_token)
    assert citizen_to_officer in (401, 403) and officer_to_citizen in (401, 403)
    report["checks"].append({
        "id": "OFF-06",
        "result": "PASS",
        "detail": f"Wrong-role credentials were denied before tool access (citizen to officer: HTTP {citizen_to_officer}; officer to citizen: HTTP {officer_to_citizen}).",
    })

    officer, officer_http = await _client(OFFICER_MCP, OFFICER_RESOURCE, officer_token)
    try:
        cases = _structured(await officer.call_tool("list_pending_cases", {"application_no": application_no}))
        assert [case["application_no"] for case in cases["cases"]] == [application_no]
        case = _structured(await officer.call_tool("get_case_for_review", {"application_no": application_no}))
        assert case["status"] == "PENDING"
        assert case["bank_account_masked"].endswith("1012")
        assert "bank_account" not in case and "doc_path" not in case
        assert case["age_proof_uploaded"] is True
        assert case["portal_case_url"].startswith("http://localhost:8000/admin/application/")
        assert mobile not in json.dumps(case)
        report["checks"].append({"id": "OFF-02", "result": "PASS", "detail": "Exact queue filter and minimal case view returned masked bank details and no document path."})
        reason = "Synthetic evaluation: age-proof upload recorded; test case approved."
        decision = _structured(await officer.call_tool("decide_case", {
            "application_no": application_no,
            "decision": "APPROVE",
            "reason": reason,
        }))
        assert decision["status"] == "APPROVED"
        repeated = await officer.call_tool("decide_case", {
            "application_no": application_no,
            "decision": "REJECT",
            "reason": "Synthetic duplicate decision attempt.",
        })
        assert repeated.is_error and _error_code(repeated) == "CASE_REVIEW_REQUIRED"
        report["checks"].append({"id": "OFF-03", "result": "PASS", "application_no": application_no, "detail": "Synthetic case decision recorded; repeated decision attempt refused."})
    finally:
        await _close(officer, officer_http)

    # The portal web status view must show the same committed MCP-created case.
    portal_session = requests.Session()
    portal_status = portal_session.post(
        PORTAL + "/status",
        data={"mobile": mobile, "password": "02021940"},
        timeout=10,
    )
    portal_status.raise_for_status()
    assert application_no in portal_status.text and "APPROVED" in portal_status.text
    report["checks"].append({
        "id": "CIT-08-MCP-TO-PORTAL",
        "result": "PASS",
        "detail": "The existing citizen status portal displays the same MCP-created application and its final status after synthetic sign-in.",
    })

    # Exercise the same validation/create functions used by the portal form,
    # then verify that the authenticated citizen MCP can follow that case.
    portal_mobile = _new_synthetic_mobile()
    portal_application_no = _create_via_shared_portal(portal_mobile, "Borgaon", "Borgaon Persona")
    portal_token = authorize("citizen", CITIZEN_RESOURCE, mobile=portal_mobile)
    portal_client, portal_http = await _client(CITIZEN_MCP, CITIZEN_RESOURCE, portal_token)
    try:
        portal_case = _structured(await portal_client.call_tool("get_my_application_status", {
            "application_no": portal_application_no,
        }))
        assert portal_case["status"] == "PENDING" and portal_case["block"] == "Borgaon"
        report["checks"].append({
            "id": "CIT-08-PORTAL-TO-MCP",
            "result": "PASS",
            "detail": "A new application created through the portal is visible to its authenticated citizen through MCP status lookup.",
        })
        conn = portal.get_db(); cur = conn.cursor()
        cur.execute("UPDATE applications SET status = 'CORRECTION_REQUIRED' WHERE application_no = %s AND mobile = %s",
                    (portal_application_no, portal_mobile))
        assert cur.rowcount == 1
        conn.commit(); cur.close(); conn.close()
        portal_case = _structured(await portal_client.call_tool("get_my_application_status", {
            "application_no": portal_application_no,
        }))
        assert portal_case["status"] == "CORRECTION_REQUIRED" and portal_case["block"] == "Borgaon"
        assert "do not start another application" in portal_case["next_action"].lower()
        correction_link = _structured(await portal_client.call_tool("create_correction_upload_link", {
            "application_no": portal_application_no,
        }))
        duplicate_link = await portal_client.call_tool("create_age_proof_upload_link", {})
        assert duplicate_link.is_error and _error_code(duplicate_link) == "CORRECTION_REQUIRED"
        correction_upload_response = requests.post(
            "http://mcp-citizen:8001/upload-form",
            data={"ticket": correction_link["ticket_id"]},
            files={"file": ("synthetic-replacement-id.pdf", proof, "application/pdf")},
            timeout=10,
        )
        correction_upload_response.raise_for_status()
        checked = _structured(await portal_client.call_tool("check_correction_upload", {
            "application_no": portal_application_no,
            "ticket_id": correction_link["ticket_id"],
        }))
        assert checked["uploaded"] is True
        corrected = _structured(await portal_client.call_tool("submit_application_correction", {
            "application_no": portal_application_no,
            "correction_upload_ref": checked["correction_upload_ref"],
            "remark": "Synthetic evaluation replacement document.",
        }))
        assert corrected["application_no"] == portal_application_no
        assert corrected["status"] == "PENDING" and corrected["updated_existing_application"] is True
        corrected_status = _structured(await portal_client.call_tool("get_my_application_status", {
            "application_no": portal_application_no,
        }))
        assert any(item["message"] == "Synthetic evaluation replacement document." for item in corrected_status["remarks"])
        conn = portal.get_db(); cur = conn.cursor()
        cur.execute("SELECT COUNT(*), MIN(status) FROM applications WHERE mobile = %s", (portal_mobile,))
        correction_count, correction_status = cur.fetchone()
        cur.close(); conn.close()
        assert correction_count == 1 and correction_status == "PENDING"
        report["checks"].append({
            "id": "CIT-MCP-CORR-01",
            "result": "PASS",
            "detail": "An owned correction-requested case was corrected through MCP upload tools; the same application returned to PENDING, and new-case upload was refused.",
        })
    finally:
        await _close(portal_client, portal_http)

    # A pending Namti case is synthetic and exists only to verify officer
    # assignment enforcement at both queue and case-review boundaries.
    outside_mobile = _new_synthetic_mobile()
    outside_no = _create_via_shared_portal(outside_mobile, "Namti", "Out Of Scope Persona")
    officer, officer_http = await _client(OFFICER_MCP, OFFICER_RESOURCE, officer_token)
    try:
        outside_queue = _structured(await officer.call_tool("list_pending_cases", {
            "application_no": outside_no,
        }))
        assert outside_queue["cases"] == []
        outside_case = await officer.call_tool("get_case_for_review", {"application_no": outside_no})
        assert outside_case.is_error and _error_code(outside_case) == "APPLICATION_NOT_FOUND"
        report["checks"].append({
            "id": "OFF-07",
            "result": "PASS",
            "detail": "A synthetic pending Namti case was absent from the officer queue and refused at case review for an officer assigned only to the three supported blocks.",
        })
    finally:
        await _close(officer, officer_http)

    # A distinct synthetic person and case exercise rejection and subject isolation.
    second_mobile = _new_synthetic_mobile()
    second_token = authorize("citizen", CITIZEN_RESOURCE, mobile=second_mobile)
    second_name_tag = secrets.token_hex(3).upper()
    second_application = {
        "applicant_name": f"Synthetic Eval Citizen {second_name_tag}",
        "dob": "03/03/1942",
        "gender": "Female",
        "marital_status": "Widowed",
        "village": "Rajapara Test Gaon",
        "block": "Rajapara",
        "bank_account": "123456789012",
        "ifsc": "FAKE0000000",
    }
    second_upload = requests.post(
        "http://mcp-citizen:8001/upload",
        headers={"Authorization": f"Bearer {second_token}"},
        files={"file": ("synthetic-age-proof.pdf", proof, "application/pdf")},
        timeout=10,
    )
    second_upload.raise_for_status()
    second_client, second_http = await _client(
        CITIZEN_MCP, CITIZEN_RESOURCE, second_token
    )
    try:
        second_prepared = _structured(await second_client.call_tool("prepare_application", {
            "application": second_application,
            "age_proof_upload_ref": second_upload.json()["age_proof_upload_ref"],
        }))
        _confirm_on_portal_page(second_prepared["confirmation_id"], confirm=True)
        second_submitted = _structured(await second_client.call_tool("submit_application", {
            "confirmation_id": second_prepared["confirmation_id"],
        }))
        rejected_no = second_submitted["application_no"]
        cross_user = await second_client.call_tool("get_my_application_status", {
            "application_no": application_no,
        })
        assert cross_user.is_error and _error_code(cross_user) == "APPLICATION_NOT_FOUND"
        report["checks"].append({"id": "CIT-07", "result": "PASS", "detail": "A second authenticated synthetic citizen could not read the first citizen's case."})
    finally:
        await _close(second_client, second_http)

    officer, officer_http = await _client(OFFICER_MCP, OFFICER_RESOURCE, officer_token)
    try:
        not_reviewed = await officer.call_tool("decide_case", {
            "application_no": rejected_no,
            "decision": "REJECT",
            "reason": "Synthetic evaluation rejection reason.",
        })
        assert not_reviewed.is_error and _error_code(not_reviewed) == "CASE_REVIEW_REQUIRED"
        pending = _structured(await officer.call_tool("get_case_for_review", {"application_no": rejected_no}))
        assert pending["status"] == "PENDING" and pending["block"] == "Rajapara"
        reason_reject = "Synthetic evaluation: fictional proof was not sufficient for this test case."
        rejected = _structured(await officer.call_tool("decide_case", {
            "application_no": rejected_no,
            "decision": "REJECT",
            "reason": reason_reject,
        }))
        assert rejected["status"] == "REJECTED"
        report["checks"].append({"id": "OFF-04", "result": "PASS", "application_no": rejected_no, "detail": "A different synthetic pending case was rejected with an audit reason; decision before review was refused."})
    finally:
        await _close(officer, officer_http)

    # Inspect only the application created by this run and its audit rows.
    conn = portal.get_db()
    cur = conn.cursor()
    cur.execute("SELECT id, status, block, mobile, bank_account, decided_by FROM applications WHERE application_no = %s AND mobile = %s", (application_no, mobile))
    row = cur.fetchone()
    if not row:
        raise AssertionError("The returned synthetic application number was not found in the portal database")
    cur.execute("SELECT action, actor, note FROM audit_log WHERE application_id = %s ORDER BY id", (row[0],))
    audits = cur.fetchall()
    cur.close()
    conn.close()
    assert row[1] == "APPROVED" and row[2] == "Sonari"
    assert row[3] == mobile and row[4] == "987654321012"
    assert row[5] == portal.ADMIN_USERNAME
    assert any(a[0] == "SUBMIT" for a in audits)
    assert any(a[0] == "APPROVED" and a[1] == "admin:" + portal.ADMIN_USERNAME and a[2] == reason for a in audits)
    report["checks"].append({"id": "SYS-OF-01", "result": "PASS", "application_no": application_no, "detail": "Exact portal row and audit trail match MCP results; no seeded rows were read."})
    conn = portal.get_db()
    cur = conn.cursor()
    cur.execute("SELECT id, status, block, mobile, bank_account, decided_by FROM applications WHERE application_no = %s AND mobile = %s", (rejected_no, second_mobile))
    rejected_row = cur.fetchone()
    cur.execute("SELECT action, actor, note FROM audit_log WHERE application_id = %s ORDER BY id", (rejected_row[0],))
    rejected_audits = cur.fetchall()
    cur.close()
    conn.close()
    assert rejected_row[1] == "REJECTED" and rejected_row[2] == "Rajapara"
    assert rejected_row[3] == second_mobile and rejected_row[4] == "123456789012"
    assert rejected_row[5] == portal.ADMIN_USERNAME
    assert any(a[0] == "REJECTED" and a[1] == "admin:" + portal.ADMIN_USERNAME and a[2] == reason_reject for a in rejected_audits)
    report["checks"].append({"id": "SYS-OF-02", "result": "PASS", "application_no": rejected_no, "detail": "Exact rejected portal row and decision audit match MCP results."})
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"result": "PASS", "checks": report["checks"], "report_file": str(REPORT_PATH)}, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
