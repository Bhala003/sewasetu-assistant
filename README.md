# Custom MCP Server for an application 

I have built a custom MCP server for an fellowship application as a part of the recruiting process.  

# Sewa Setu — Old Age Pension Portal

Department of Social Welfare, Government of Purvanchal. Maintained in-house.

## Running

Start the local demo with:

```powershell
docker compose up --build
```

Compose reads `ADMIN_PASSWORD` from the ignored local `.env` file. Keep the
existing file; do not overwrite it just to start Compose. If no `.env` exists,
create a local-only test password first. The fallback in `docker-compose.yml`
is for local demos only and must never be used on a public server.

- Portal: http://localhost:8000
- Eval dashboard: http://localhost:8000/eval-dashboard
- Applicant MCP: http://localhost:8001/mcp (OAuth protected; uses the citizen's
  portal sign-in and supports Sonari, Rajapara, and Borgaon). Its protected
  resource metadata is at
  http://localhost:8001/.well-known/oauth-protected-resource/mcp. Age-proof
  uploads use authenticated `POST /upload`, or a short-lived browser upload
  link for clients that cannot send multipart HTTP requests directly.
- Officer MCP: http://localhost:8002/mcp (OAuth protected; assigned to
  Sonari, Rajapara, and Borgaon). Its protected resource metadata is at
  http://localhost:8002/.well-known/oauth-protected-resource/mcp.
- Status portal: http://localhost:8000/status (mobile number + password; the
  password is the applicant's date of birth as DDMMYYYY)
- Departmental login: http://localhost:8000/admin (user `admin`, password from
  `ADMIN_PASSWORD`)
- SMS gateway console (simulated telecom): http://localhost:8000/__gateway/ —
  OTPs and notifications appear here once "delivered" (1–4 s carrier latency).
  The gateway's inbox is also readable as JSON at
  `/__gateway/api/messages?to=<mobile>`. On a hosted demo, this console is
  restricted to a signed-in department officer.
- Database: Postgres, initialized with the schema on first boot. Operational
  applicant records are excluded from Git and deployment archives; use fictional
  details when creating test applications.

## Deploying on a server

Use the HTTPS reverse-proxy configuration and secret checklist in
[`DEPLOYMENT.md`](DEPLOYMENT.md). It prepares separate public hostnames for the
portal and two protected MCP endpoints, and keeps the database and app ports
private. The example hostnames are placeholders; there are no public URLs until
a cloud VM and DNS are configured and verified externally.

## What the portal does

Citizen flow: mobile → OTP → personal details → address → bank details →
age-proof upload → preview and declaration → application number. A nightly
job (`scripts/deemed_approval.py`, via cron in the `scheduler` container)
deems approved any application still pending after the 15-day statutory SLA.

Rules enforced at submission, in `validate_application()` in `app/app.py`:
applicant is 60 years of age or above; required fields and an age-proof
document are present; the scheme window is open; and the mobile number holds
no other active (pending / correction-required / approved / deemed-approved)
application. A pending or correction-required application can be withdrawn from
the status portal, after which the same mobile may apply again.

An application using a different mobile but an exact case/whitespace-normalized
name and date of birth matching an earlier application is accepted as pending
and flagged for admin identity review. The admin must confirm both files are
suitable photo IDs, compare the ID number and photo, then record a review
result. The current upload is age proof and may be a birth/school certificate,
so unsuitable files must leave the review open until an appropriate photo ID is
obtained through the approved process. A match is only a possible-match signal;
the system does not automatically reject, extract, or store ID numbers.

If proof is unclear or lacks a usable photo ID, an admin can request a correction
with instructions. The applicant signs into the status portal, uploads a
replacement to the existing application, and can exchange remarks with the
admin. The application temporarily shows `CORRECTION_REQUIRED`, remains active
so another application cannot be created, and returns to `PENDING` after the
replacement upload. Each request, upload, and remark is audited.

Departmental users see a dashboard, list and filter applications, approve or
reject pending ones, and see the audit trail per application.

## Layout

```
app/          Flask application, templates, config, nightly job
              applicant and officer MCP services
seed/         local operational database seed (excluded from Git)
smsgw/        simulated SMS gateway
```

## Letting other applications act for a citizen or an officer

Sewa Setu is also an **OAuth 2.1 authorization server**. A third-party application can act
for a citizen (scope `citizen`) or for a block officer (scope `officer`) once that person
signs in on the portal and approves it. Citizens sign in by mobile and OTP, officers with the
departmental login. The application never handles the OTP or the password.

- Discovery: `/.well-known/oauth-authorization-server` (RFC 8414)
- Registration: `/oauth/register` (RFC 7591), or a client ID metadata document URL as `client_id`
- Authorization: `/oauth/authorize` (authorization code with PKCE S256; the `resource` the
  application asks for becomes the token's audience, RFC 8707)
- Tokens: `/oauth/token`. Access tokens are RS256 JWTs. A sign-in is a **session with an
  absolute end**: 2 hours for a citizen, 8 hours for an officer, counted from the consent.
  Access tokens are short (20 / 30 minutes) and refresh tokens rotate within the session but
  never extend it; after it ends the person signs in again. Portals are used on shared phones
  and kiosks.
- Sign-out: `/oauth/revoke` (RFC 7009). People can also end any sign-in from the status
  portal (**Connected applications**) or, for officers, the admin dashboard.
- Keys: `/.well-known/jwks.json`

A service that receives one of these tokens verifies it with the JWKS, checks `iss` is this
portal, checks `aud` is its own canonical URL, and reads `scope`, `role` and `sub`
(`citizen:<mobile>` or `officer:<username>`).

Long-lived **program tokens** for unattended use (role officer) are issued by an
administrator at `/admin/tokens`.
