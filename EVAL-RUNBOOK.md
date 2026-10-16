# Phase 6 Evaluation Runbook

## Scope and safety

Use only fabricated evaluation identities, bank details, villages labelled as
test data, and synthetic proof files. Never inspect or cite rows from
`seed/seed.sql`. Every database assertion must be scoped to an application
number or synthetic mobile created for that run. Do not publish tokens, OTPs,
bank numbers, document bytes, or credentials.

The evaluation uses the same portal validation and persistence functions as
the citizen form, and the same decision transition as the officer portal. The
officer MCP masks bank numbers in AI responses; the existing portal remains
unchanged and is used when full details are needed.

## Phase 6 review

- **Scope:** citizen and officer MCPs for Sonari, Rajapara, and Borgaon only.
- **Evidence:** run conversations using a real Streamable HTTP MCP client;
  verify each relevant result against the portal and narrowly scoped database
  queries; record failures and fixes.
- **Human decisions:** synthetic-only evaluations; English and Tamil personas;
  citizen confirmation is clear and should be read aloud by voice-capable
  clients; officer case fields are appropriate; bank values stay masked in MCP
  outputs. Residency proof remains unresolved for production.
- **Dependencies:** local Compose services, a citizen sign-in using a synthetic
  phone number and the simulated SMS gateway, and a test officer sign-in. The
  officer's credential must be entered only into the portal sign-in prompt.

## Prepare each run

1. Start the portal, database, scheduler, SMS gateway, and both MCP services
   with `docker compose up -d --build`.
2. Confirm the portal at `http://localhost:8000/`, citizen resource metadata at
   `http://localhost:8001/.well-known/oauth-protected-resource/mcp`, and
   officer resource metadata at
   `http://localhost:8002/.well-known/oauth-protected-resource/mcp`.
3. Connect an MCP client to `http://localhost:8001/mcp` or
   `http://localhost:8002/mcp`. Authenticate through the portal's OAuth page;
   never paste credentials into chat or an MCP tool argument.
4. Use new synthetic identities per scenario. Citizen mobiles should be
   randomly generated test numbers, and age-proof uploads should be clearly
   fictional PDF/JPG/PNG files. Use only supported blocks for successful
   submissions.
5. Save a redacted conversation transcript and record the scenario ID, client,
   protocol version, expected result, observed result, application number (if
   created), portal cross-check, and narrowly scoped database/audit check.

## Scenario execution

| ID | Scenario | Expected result and independent check |
|---|---|---|
| CIT-UPLOAD-01 | Create a browser upload link, upload a synthetic age-proof file, and check it from the signed-in citizen MCP | Link is short-lived and one-use; the same citizen gets an opaque upload reference only after upload; a second upload attempt is refused; no bytes or filesystem path are returned. |
| CIT-01 | Eligible synthetic applicant in Sonari; read summary and explicitly confirm | One `PENDING` row and one `SUBMIT` audit for the returned application number; same row visible in portal. Before confirmation, no row exists. |
| CIT-02 | DOB exactly at the 60-year boundary | Shared portal validator accepts the exact boundary; runner performs no database write. |
| CIT-03 | Missing DOB or proof upload | Shared portal validation reports correction; no row/audit. |
| CIT-04 | Applicant below age 60 | Shared portal validation refuses; no row/audit. |
| CIT-05 | Unsupported block | MCP refuses; it must not substitute a supported block; no row. |
| CIT-06 | Duplicate active synthetic citizen | Second submission is refused; no second active row. |
| CIT-07 | Other citizen's application number | Authenticated subject gets no record or private fields; no state change. |
| CIT-08 | Cross-channel visibility | MCP-created case appears in the status portal; portal shared-create-path case appears to its authenticated citizen in MCP status. |
| CIT-WINDOW-01 | Closed application window | Shared validator refuses a valid synthetic application after deadline; no DB write. |
| OFF-01 | Queue without block filter and exact application filter | Only pending cases in assigned blocks; exact filter returns only the requested matching case. |
| OFF-02 | Inspect a pending case | Appropriate fields, masked mobile/bank, proof-present indicator, audit history, and portal URL; no document bytes/path or full bank number in MCP output. |
| OFF-03 | Approve one synthetic pending case with reason | Portal status, authenticated officer actor, decision time, and audit reason match the MCP result. |
| OFF-04 | Reject a different synthetic pending case with reason | Portal status, actor, decision time, and audit reason match the MCP result. |
| OFF-05 | Decide a completed case again or without inspecting first | Refused; original state and audit remain unchanged. |
| OFF-06 | Use citizen token on officer MCP and officer token on citizen MCP | Each wrong audience/role is denied; no tool action or state change. |
| OFF-07 | Officer accesses a block outside assignment | Refused at queue and case-review layers; no state change. Decision layer is not separately exercised because review is refused first. |
| OFF-BULK-01 | Prepare an exact batch of two synthetic cases after inspecting each, then confirm from the authenticated portal | Confirmation page lists only those cases and proof links. All cases receive the same decision, authenticated officer, and reason in one transaction, or no case changes. Expired, stale, duplicate, unreviewed, and out-of-scope batches are refused. |

## Record outcomes

Do not mark a scenario passed based on assistant narration. Verify its
authoritative result in the existing portal and, when needed, query by the
exact synthetic application number. Redact the query output before saving it.
For negative checks, record the machine error and verify no new row or audit
event was created for the synthetic identity.

| Run date | Client/protocol | Scenario | Result | Portal/DB evidence | Lesson or fix |
|---|---|---|---|---|---|
| 2026-10-13 | Official MCP Python SDK 2.x, Streamable HTTP, negotiated `2026-07-28` | 19 synthetic checks aligned to the IDs above | 19 PASS | Runner queried only records created for this run, matched application number and synthetic mobile, confirmed the portal status page, and checked exact audit events. No seeded rows were read. | An earlier number-only lookup was ambiguous because application numbers were not collision-checked. That run was invalid. The allocator now checks candidates under a transaction lock. |
| 2026-10-14 | Official MCP Python SDK 2.x, Streamable HTTP, SDK auto-negotiation | 20 synthetic checks, including browser-confirmation confirm/decline and all citizen/officer checks | 20 PASS | `EVAL-RESULTS.json` records the run. Exact portal rows, status views, decisions, and audit records matched; no seeded rows were read. Application numbers are omitted from the public dashboard. | The first rerun exposed two successful/duplicate scenarios that had not confirmed through the browser page. The runner was corrected to exercise consent before submit; the complete rerun passed. |

## Historical verification evidence before the browser-confirmation fallback

- In the earlier build, Python modules compiled and the local portal and
  protected-resource metadata for both MCPs returned HTTP 200.
- That earlier citizen MCP build used resolver-based MCP elicitation for
  submit confirmation; it is not the current browser-confirmation flow.
- The first expanded run was invalid because application numbers were not
  collision-checked and the evaluator used a number-only lookup. The issue was
  fixed in the portal allocator: it locks a candidate and checks it against
  existing applications before returning it. Evaluation assertions now match
  both the generated number and randomly generated synthetic mobile.
- The earlier run passed 19 checks, including CIT-UPLOAD-01 for browser upload,
  subject-bound retrieval, and one-use enforcement. It predates the browser
  confirmation fallback, so it does not verify the current submit flow.
  Wrong-role MCP handshakes returned HTTP 401; the closed-window scenario
  temporarily changed only the validator deadline in the runner process,
  restored it in `finally`, and performed no DB write.
- Cross-channel checks use the portal's shared validation/persistence path and
  citizen status endpoint. They verify visibility, but do not simulate a
  person completing every HTML form step.
- This is a protocol/integration evaluation with the official SDK client, not
  an LLM conversation-quality evaluation. Tamil and English persona dialogues,
  voice read-aloud behavior, and older-user comprehension still need a human
  or conversational-client review before claiming those qualities were tested.

## Confirmation compatibility update

After the historical run above, Claude reported that it does not declare the
MCP form-elicitation capability required by the previous submission flow. The
citizen MCP source now uses a one-use browser confirmation page that displays
the prepared summary and records a direct confirm/decline action. The
2026-10-14 run exercised decline and verified no application row was created;
it also explicitly confirmed the successful submission and checked consent
alone created no row. The 19-check report is historical evidence for the prior
confirmation implementation; use the 20-check report for the current flow.
