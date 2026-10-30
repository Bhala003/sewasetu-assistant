# Phase 3: MCP Contracts and Authorization Boundary

## Status and scope

Phase 3 was reviewed after Phase 2 closed. This document specifies two separate
Streamable HTTP MCP resources. The applicant resource helps citizens apply and
follow up. The officer resource helps an authenticated officer review and decide
cases. The Flask portal and PostgreSQL database remain the system of record.

The applicant MCP supports only **Sonari, Rajapara, and Borgaon**. The existing
browser portal retains its current six-block scope. The synthetic officer is
assigned those same three blocks. That assignment is enforced at the MCP
resource, not inferred from a block argument supplied by the client.

The MCP reuses the portal's current validation and persistence logic. It does
not add a separate age-proof category rule: the document types named during
planning are conversational examples only. The current portal checks the upload
extension and size, but does not verify document contents. Officer MCP responses
mask bank account numbers; the unchanged officer portal remains available when
full numbers are required.

## Resources and endpoints

| Resource | Local endpoint | OAuth resource/audience | Required role and scope | Block policy |
|---|---|---|---|---|
| Applicant MCP | `http://localhost:8001/mcp` | Exact applicant MCP resource URI | `role=citizen`, `scope=citizen`, `kind=access` | Application tools accept Sonari, Rajapara, Borgaon only |
| Officer MCP | `http://localhost:8002/mcp` | Exact officer MCP resource URI | `role=officer`, `scope=officer`, `kind=access` | Queue and decision tools limited to Sonari, Rajapara, Borgaon |

Each is an independent server using MCP **2026-07-28 Streamable HTTP**. The
MCP endpoint accepts POST requests; each JSON-RPC request is its own HTTP
request, with a JSON or request-scoped SSE response. The 2026 path has no
`initialize` handshake, GET event stream, or MCP session ID. The official SDK
also serves older 2025-era clients through its compatibility path, including
their `initialize` handshake; stateless HTTP still avoids issuing session IDs.
The server may keep short-lived, subject-bound application confirmation and
upload state in bounded process memory; that state is never treated as MCP
authentication or as a second application store. Local servers bind to
localhost. Production URLs must use HTTPS. Each resource publishes OAuth
Protected Resource Metadata (RFC 9728) identifying the portal's authorization
server and required scope, and returns a 401 challenge that points clients to
that metadata. For protocol `2026-07-28`, each POST carries `MCP-Protocol-Version`,
`Mcp-Method`, and, for tool calls, `Mcp-Name`; the SDK handles and validates
these headers. The portal publishes Authorization Server Metadata (RFC 8414),
JWKS, dynamic client registration (RFC 7591), client ID Metadata Document
support, authorization-response issuer identification (RFC 9207), and accepts
resource-bound authorization requests (RFC 8707).

Deployment configuration is per service: `PORTAL_OAUTH_ISSUER`,
`CITIZEN_MCP_PUBLIC_URL`, `OFFICER_MCP_PUBLIC_URL`, and a shared configured
block allowlist/assignment. Local defaults are `http://localhost:8000`,
`http://localhost:8001/mcp`, and `http://localhost:8002/mcp`. OAuth `resource`
and token `aud` must equal the corresponding complete MCP endpoint URI, not
just its origin. Production must set all three URLs to HTTPS values and must
not accept client-supplied overrides for block configuration. Upload storage
uses the same persistent volume as the portal.

The MCP services validate access tokens using the portal issuer's JWKS and
require exact issuer, audience, expiry, access-token kind, role, and scope
matches. The signed `sub` claim is authoritative: citizen subjects have the
portal form `citizen:<mobile>` and officer subjects have the form
`officer:<username>`. Tool arguments never override that identity. The current
starter has one configured officer login and no block-assignment table, so the
synthetic officer assignment is a server-side configuration for this exercise;
production must use a department-owned officer-to-block assignment source.

## Applicant MCP tools

All applicant tools require an access token for the applicant MCP resource with
`role=citizen` and `scope=citizen`. The service obtains the citizen mobile only
from the verified subject claim.

| Tool | Input | Result and invariants |
|---|---|---|
| `get_scheme_information` | No personal identifiers | Returns scheme rules sourced from portal configuration and the documented prototype assumptions. Clearly labels the unresolved formal residency rule and current document-content verification limit. |
| `create_age_proof_upload_link` | No personal identifiers | Returns a short-lived, one-use browser upload link and opaque ticket bound to the authenticated citizen. The ticket appears only in the URL fragment; the upload form submits it in the request body. |
| `check_age_proof_upload` | Opaque upload ticket | Returns pending until the upload is complete; then returns the subject-bound upload reference needed by `prepare_application`. Never returns uploaded bytes or a filesystem path. |
| `create_correction_upload_link` | Existing application number | Requires the verified citizen to own an application in `CORRECTION_REQUIRED`; returns a one-use ticket bound to that exact application and citizen. |
| `check_correction_upload` | Existing application number and opaque ticket | Rechecks ownership, correction status, ticket purpose and application binding; returns an opaque correction upload reference only. |
| `submit_application_correction` | Existing application number, correction upload reference, optional remark | Uses the shared portal correction transition to replace the document on the owned case, return it to `PENDING`, and add an optional applicant remark. It cannot create a new application. |
| `prepare_application` | Required form fields and an uploaded-document reference | Checks the selected block against the MCP allowlist, then calls the portal's `validate_application()` with the same data and document path. Returns field errors and, if valid, a short-lived opaque confirmation ID, a human-readable summary, and a Sewa Setu browser confirmation URL. Creates no application or submit audit event. The confirmation is bound to the verified subject and exact data. |
| `submit_application` | One-time confirmation ID | Refuses submission until the applicant has opened the browser confirmation URL and explicitly confirmed the exact prepared summary. The page displays masked account and mobile numbers, has separate confirm/decline actions, and works without MCP elicitation support. After consent, submit verifies the confirmation belongs to the token subject and has not expired or been used, reruns shared validation, then calls shared `submit_application()` to enforce the active-mobile duplicate rule and create cross-mobile identity-review flags atomically. Returns the actual application number and status without disclosing any matched application. |
| `list_my_applications` | Optional status filter and bounded pagination | Queries only records belonging to the mobile derived from the verified subject. Returns application number, block, status, dates, and correction guidance when needed; omits bank data and document bytes. |
| `get_my_application_status` | Application number | Returns status and applicant-visible remarks only when the application belongs to the verified citizen. A supplied application number is a selector, never proof of ownership. For `CORRECTION_REQUIRED`, guides the agent to update the existing case rather than start over. |
| `withdraw_my_application` | Application number | The server verifies ownership and pending status, elicits explicit confirmation, then uses the existing portal's pending-only withdrawal transition and audit event. It refuses another citizen's application and any non-pending application. An applicant with `CORRECTION_REQUIRED` status can manage or withdraw the application through the authenticated web status portal. |

### Age-proof upload path

MCP tool arguments are not used to place document bytes in model-visible
conversation history. The applicant service exposes companion HTTPS multipart
route `POST /upload` for MCP clients that can make authenticated HTTP uploads.
For clients that cannot, `create_age_proof_upload_link` returns a one-use
browser upload link and the user uploads the file directly to the citizen MCP
host. The ticket is bound to the verified citizen, appears only in the URL
fragment, and is submitted in the form body. The assistant calls
`check_age_proof_upload` to retrieve the opaque reference after upload. Both
paths apply the portal's current extension and 5 MB size checks, store files in
the configured uploads volume, and never return file bytes or filesystem paths.
Upload links, upload references, and drafts expire after 15 minutes. Uploaded
files are stored under random server-generated names; filenames and document
contents are not logged.

## Tool argument schemas

The following JSON Schemas define the public tool inputs. Implementations must
reject unknown properties and validate bounds before accessing the portal.
Sensitive applicant values are passed only to the applicant resource and must
not be copied into tool output or service logs unless needed for the citizen's
confirmation summary.

```json
{
  "get_scheme_information": {
    "type": "object",
    "additionalProperties": false,
    "properties": {}
  },
  "create_age_proof_upload_link": {
    "type": "object",
    "additionalProperties": false,
    "properties": {}
  },
  "check_age_proof_upload": {
    "type": "object",
    "additionalProperties": false,
    "required": ["ticket_id"],
    "properties": {"ticket_id": {"type": "string", "minLength": 16, "maxLength": 256}}
  },
  "prepare_application": {
    "type": "object",
    "additionalProperties": false,
    "required": ["application", "age_proof_upload_ref"],
    "properties": {
      "application": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "applicant_name": {"type": "string", "description": "Full name as entered on the portal"},
          "dob": {"type": "string", "description": "DD/MM/YYYY, matching the existing portal"},
          "gender": {"type": "string"},
          "marital_status": {"type": "string"},
          "husband_name": {"type": "string"},
          "village": {"type": "string"},
          "block": {"type": "string", "description": "Assistant-supported blocks: Sonari, Rajapara, Borgaon"},
          "bank_account": {"type": "string"},
          "ifsc": {"type": "string", "description": "Optional on the current portal form; portal validation applies if supplied"}
        }
      },
      "age_proof_upload_ref": {"type": "string", "minLength": 16, "maxLength": 256}
    }
  },
  "submit_application": {
    "type": "object",
    "additionalProperties": false,
    "required": ["confirmation_id"],
    "properties": {
      "confirmation_id": {"type": "string", "minLength": 16, "maxLength": 256}
    }
  },
  "list_my_applications": {
    "type": "object",
    "additionalProperties": false,
    "properties": {
      "page_size": {"type": "integer", "minimum": 1, "maximum": 50},
      "cursor": {"type": "string", "maxLength": 256}
    }
  },
  "get_my_application_status": {
    "type": "object",
    "additionalProperties": false,
    "required": ["application_no"],
    "properties": {"application_no": {"type": "string", "pattern": "^SSP[0-9]{8}$"}}
  },
  "withdraw_my_application": {
    "type": "object",
    "additionalProperties": false,
    "required": ["application_no"],
    "properties": {
      "application_no": {"type": "string", "pattern": "^SSP[0-9]{8}$"}
    }
  },
  "list_pending_cases": {
    "type": "object",
    "additionalProperties": false,
    "properties": {
      "block": {"type": "string", "enum": ["Sonari", "Rajapara", "Borgaon"]},
      "application_no": {"type": "string", "pattern": "^SSP[0-9]{8}$"},
      "page_size": {"type": "integer", "minimum": 1, "maximum": 50},
      "cursor": {"type": "string", "maxLength": 256}
    }
  },
  "get_case_for_review": {
    "type": "object",
    "additionalProperties": false,
    "required": ["application_no"],
    "properties": {"application_no": {"type": "string", "pattern": "^SSP[0-9]{8}$"}}
  },
  "decide_case": {
    "type": "object",
    "additionalProperties": false,
    "required": ["application_no", "decision", "reason"],
    "properties": {
      "application_no": {"type": "string", "pattern": "^SSP[0-9]{8}$"},
      "decision": {"type": "string", "enum": ["APPROVE", "REJECT"]},
      "reason": {"type": "string", "minLength": 1, "maxLength": 1000}
    }
  }
}
```

`prepare_application` creates an opaque, short-lived confirmation record only
after shared validation succeeds. It is bound to the verified citizen subject,
canonical submitted data, and upload reference. It creates no application row.
The record expires after 15 minutes and is consumed once by
`submit_application`. A failed submit leaves no application or `SUBMIT` audit
event. Confirmation/upload records are keyed by hashes of random references,
subject-bound, TTL-limited, and removed after expiry or consumption; they are
not kept in MCP transport session state. They live in a bounded in-process cache
in the single-worker prototype, so restarts invalidate unsubmitted references;
horizontal replicas require a shared TTL store and are not enabled. A failed or
abandoned upload is cleaned from the upload volume after expiry. The browser
confirmation link carries the random reference only in its URL fragment; GET
does not record consent or mutate application state. Same-origin JSON requests
load the exact summary and record an explicit confirm or decline click. The
assistant can then retry the submit tool. The summary is available to screen
readers and can be read aloud by the assistant before the person opens the
confirmation page. Only the explicit page action allows the database
transaction to begin. This path works with MCP clients that do not implement
form elicitation.

### Output shapes

- `get_scheme_information`: configured scheme name, benefit and deadline, age
  rule, supported block subset, upload limits, and clearly labelled unresolved
  policy limitations.
- `prepare_application`: `{valid, field_errors, confirmation_id?,
  confirmation_url?, expires_in_seconds?, summary?}`. No database application
  exists until submit commits.
- `submit_application`: `{application_no, status: "PENDING", submitted_at}`
  from the committed portal result.
- Citizen list tool: records with application number, block, status, and
  submitted/decision timestamps. Status adds a relevant decision note; neither
  tool returns bank numbers or document bytes.
- Officer queue/case tools: bounded pending summaries, minimal case data,
  relevant audit events, and masked bank number only.
- `decide_case`: `{application_no, status, decided_at, decided_by, reason}`
  from the committed portal result.

## Officer MCP tools

All officer tools require an access token for the officer MCP resource with
`role=officer` and `scope=officer`. The actor is derived from the verified
`officer:<username>` subject. For this exercise, that identity is authorized for
Sonari, Rajapara, and Borgaon only.

| Tool | Input | Result and invariants |
|---|---|---|
| `list_pending_cases` | Optional assigned block or exact application number, bounded page size, opaque cursor | Lists only `PENDING` records in the officer's configured blocks. Rejects unsupported blocks; never widens scope when a filter is omitted. Returns queue-safe identifiers and minimal case fields. |
| `get_case_for_review` | Application number | Returns a case only if it is in an assigned block and still pending. Includes name, DOB, age calculated as of today, whether that age meets the configured minimum-age rule, address, household details, masked mobile, masked bank account (last four digits), IFSC, document-present flag, locally OCR-detected document category (Aadhaar/PAN/Voter ID/Passport when recognized), browser links to the portal case and authenticated document viewer, and relevant audit history; applicant mobile numbers in audit actors are masked too. Age is based only on entered DOB and is not a full eligibility decision. Document category is an unverified clue; OCR text, document bytes/path, and full bank number are not returned. The verified officer subject receives a 15-minute review marker. |
| `prepare_bulk_decision` | 2–10 exact application numbers, one decision, one reason | Requires every selected case to have a current review marker from `get_case_for_review`, be pending, and belong to an assigned block. Returns a 10-minute portal confirmation URL and makes no case changes. The authenticated officer reviews each case/document and confirms all selected cases in the portal; server-side validation applies the entire batch atomically or applies none. Each case receives its own decision audit event with the officer and shared reason. |
| `decide_case` | Application number, `APPROVE` or `REJECT`, non-empty reason | Requires a current review marker created by `get_case_for_review`, explicit decision, and recorded free-text reason. Rechecks block assignment and `PENDING` status in the same transaction as the update. Calls the shared portal decision service, sets decision time/actor, and writes an audit entry. It cannot overwrite an earlier decision. |

When a pending case has an open exact normalized name-and-DOB match from a
different mobile, `get_case_for_review` reports `identity_review_required` but
does not reveal the matched application's details. Single and bulk officer
decisions return `IDENTITY_REVIEW_REQUIRED` until an admin confirms that both
uploads are suitable photo identification, compares the ID number and photo,
and records the result in the portal. The current upload is described as age
proof and does not enforce document category or content, so a birth/school
certificate may be unsuitable; in that case the flag must remain open until
the required photo ID is obtained through the project's approved process. An
admin may instead request correction, which moves the existing application
to `CORRECTION_REQUIRED`; the applicant signs into the status portal to upload
replacement proof and exchange remarks. The same application returns to
`PENDING` after upload, remains active throughout, and is never recreated.

The officer MCP's masked representation is a privacy boundary for AI responses;
it does not change the portal's existing officer view or application record.
An officer who needs the full account number or document contents uses the
portal through the supplied browser links and existing officer login. The
document viewer requires an officer portal session, serves only files inside
the configured upload directory with an accepted file extension, and streams
the original file inline. The MCP never returns document bytes or local paths.
The portal runs bounded local OCR on supported age-proof uploads and displays
only a detected category label. It does not retain or expose OCR text or ID
numbers; officers must inspect the original document before making a decision.
Mobile is masked in MCP output.
No new
OTP or bank-number reveal flow is part of this prototype.

## Common error contract

Authentication and authorization failures use HTTP responses: `401` for a
missing, expired, invalid, wrong-issuer, or wrong-audience token; `403` for a
valid token with the wrong role/scope or a block outside the configured
assignment. A 401 response includes a `WWW-Authenticate` challenge pointing to
the resource's RFC 9728 metadata.

Tool-level failures are returned as MCP tool errors with a stable machine code
and a plain-language message. They do not include SQL, stack traces, local file
paths, full bank values, OTPs, or tokens.

| Code | Meaning |
|---|---|
| `VALIDATION_FAILED` | Portal shared validation rejected one or more fields; include field-level fixes only |
| `BLOCK_OUT_OF_SCOPE` | Selected or requested block is outside this resource's allowlist |
| `UPLOAD_INVALID` | Missing, expired, wrong-owner, unsupported, or oversized upload reference |
| `CONFIRMATION_REQUIRED` | Citizen has not confirmed the exact prepared summary |
| `CONFIRMATION_EXPIRED` | Prepared application confirmation expired or was already consumed |
| `DUPLICATE_ACTIVE_APPLICATION` | The citizen already has an active application |
| `IDENTITY_REVIEW_REQUIRED` | Admin must confirm suitable photo IDs are available, compare ID numbers and photos for an exact normalized name-and-DOB match, and record the result before a decision |
| `APPLICATION_NOT_FOUND` | Application is absent or not owned/assigned; avoid revealing which case applies to another user |
| `NOT_PENDING` | Officer decision attempted for a case that is not pending |
| `CASE_REVIEW_REQUIRED` | The officer must retrieve and review this case before deciding it |
| `REASON_REQUIRED` | Officer decision lacks a non-empty reason |
| `RETRYABLE` | Temporary portal/database failure; no success claim and safe retry guidance |

## Authorization and data flow

```mermaid
sequenceDiagram
    participant C as MCP client
    participant M as Applicant or officer MCP
    participant P as Portal OAuth server
    participant D as Portal database/services
    C->>M: MCP POST without a token
    M-->>C: 401 + RFC 9728 resource-metadata challenge
    C->>M: GET RFC 9728 resource metadata
    M-->>C: Portal authorization server + required scope
    C->>P: OAuth authorization code + PKCE, resource=exact MCP URI
    P->>P: Citizen OTP or officer departmental login, then consent
    P-->>C: Short-lived access token with audience, role, scope, subject
    C->>M: Streamable HTTP POST + Bearer token (every request)
    M->>M: Validate signature, issuer, audience, expiry, kind, role, scope
    M->>D: Shared portal validation/query/decision with derived subject
    D-->>M: Committed system-of-record result and audit state
    M-->>C: Minimal result; never claim success before commit
```

The applicant and officer resources have different audiences; a token for one
must fail at the other. Neither MCP service handles the citizen's OTP or
officer's password; those are entered only on the portal's own authorization
pages. The server validates `Origin` on incoming requests and rejects a present
invalid origin with 403. It binds local listeners to loopback and uses HTTPS in
production.

## Threat notes

- **Cross-citizen access:** Derive mobile from `sub`; every read/withdraw query
  includes that mobile in its database predicate. Never trust chat-provided
  mobile or application number for ownership.
- **Cross-role/confused deputy:** Validate role, scope, issuer, exact audience,
  and access-token kind on every request. Separate endpoints and audiences.
- **Officer block escalation:** Apply the configured block set on list, case
  detail, and decision. Recheck it inside the decision transaction; do not
  trust a model-supplied block or an unscoped application ID.
- **Duplicate/replayed submission:** Bind a short-lived draft to subject and
  exact summary, consume it once, revalidate and recheck duplicate state inside
  a transaction. A repeated call must not create a second record.
- **Decision replay/race:** Update only `PENDING`; make status transition,
  decision actor, reason, and audit record atomic. A second decision is refused.
- **False confirmation:** The service itself elicits the exact summary and
  requires an accepted response on the current request. It does not infer
  consent from earlier conversation, prior tool output, or a model-supplied flag.
- **Sensitive data in model context/logs:** Mask officer bank numbers, do not
  expose upload bytes or paths, never log tokens/OTP/document contents, and
  return only fields needed for the task.
- **Streamable HTTP attacks:** Validate `Origin`, reject invalid origins, bind
  local listeners to loopback, and use HTTPS in production. Do not use request
  metadata, protocol headers, or application confirmation IDs as identity.
- **Upload abuse:** Authenticate and bind the upload reference to the citizen
  subject and draft; enforce size/type, safe filenames, and expiry; do not
  publish uploaded content through MCP resources.
- **Audit integrity:** Use the verified subject as actor; store decisions and
  application state in one transaction. Tool responses report success only
  after commit.

## Standards references

- [MCP 2026-07-28 Streamable HTTP transport](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)
- [MCP 2026-07-28 authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)
- [Official Python MCP SDK v2 authorization](https://github.com/modelcontextprotocol/python-sdk/blob/main/docs/run/authorization.md)
- [OAuth 2.0 Protected Resource Metadata, RFC 9728](https://www.rfc-editor.org/rfc/rfc9728.html)
- [OAuth 2.0 Authorization Server Metadata, RFC 8414](https://www.rfc-editor.org/rfc/rfc8414.html)
- [OAuth 2.0 Resource Indicators, RFC 8707](https://www.rfc-editor.org/rfc/rfc8707.html)
- [OAuth 2.0 Dynamic Client Registration, RFC 7591](https://www.rfc-editor.org/rfc/rfc7591.html)
- [OAuth 2.0 Authorization Server Issuer Identification, RFC 9207](https://www.rfc-editor.org/rfc/rfc9207.html)

## Phase 3 completion checklist

- [x] Separate applicant and officer resources, roles, audiences, and tool sets specified.
- [x] Tool inputs, outputs, block scope, confirmation, errors, and data minimization specified.
- [x] OAuth identity derivation and authorization boundary specified against the existing portal.
- [x] Auth/data-flow diagram and threat notes recorded.
- [x] Local endpoint and deployment URL configuration shape specified.
- [ ] Implement and verify both Streamable HTTP servers and OAuth protected-resource discovery in the later implementation phases.
