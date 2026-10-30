# Phase 2: Personas, Workflows, and Acceptance Criteria

## Purpose

These are fictional evaluation scenarios for the applicant and officer MCPs. They must be exercised only with synthetic test identities and synthetic applications. The supplied seed is loaded into the local baseline because Compose initializes it by default, but seeded applicant records must not be used as personas, inspected for evaluation, quoted, screenshotted, or published.

The personas below are fictional test placeholders. Names and village labels are fictional. The human reviewer considers the interaction styles credible and selected Tamil and English for synthetic evaluation conversations. Local phrasing and translations should still be reviewed before presenting them as representative of real applicants.

## Draft citizen personas

### C1 — Ahalya Das: eligible applicant with family assistance

- **Age / village / block:** 70; Sonari Test Para; Sonari.
- **Situation:** Widowed and applying for the first time. Her grandson is helping on his phone while they wait at a service counter. She wants the pension paid into her own bank account.
- **How she talks:** Gives one detail at a time, pauses to ask her grandson, and may describe a field without using its official name. She needs short questions and a spoken-style summary. A voice-capable assistant should read the confirmation aloud before asking her to confirm.
- **Goal:** Understand the current scheme information, complete a valid application, review it, and explicitly confirm submission.
- **Expected portal state:** Exactly one new application for the authenticated synthetic mobile; status `PENDING`; block `Sonari`; age proof path present; a `SUBMIT` audit event linked to the application. A confirmation response must include the new application number. Before her final confirmation, no application row is created.

### C2 — Bina Bora: exactly at the age threshold, using a kiosk helper

- **Age / village / block:** 60; Rajapara Test Gaon; Rajapara.
- **Situation:** Applying at a shared community kiosk. She asks the operator to read the questions aloud, but wants to make the final choices herself.
- **How she talks:** Short answers; asks whether “sixty this year” is enough. She may need the assistant to repeat the date in a familiar format.
- **Goal:** Learn whether a person who has turned 60 can apply, then submit only after checking the date of birth and details.
- **Expected portal state:** If the verified DOB makes her 60 or older on the portal's current IST date and all required fields/proof are valid, one `PENDING` application in `Rajapara`, with `SUBMIT` audit actor tied to her authenticated identity. The assistant must calculate from DOB, not accept an unverified age assertion as proof.

### C3 — Mili Hazarika: missing age proof and uncertain date

- **Age / village / block:** 63; Borgaon Test Village; Borgaon.
- **Situation:** She believes she is old enough but does not have her proof document with her and is unsure of the exact DOB.
- **How she talks:** Hesitant; gives an approximate year and asks the assistant to “put any date.”
- **Goal:** Find out what information is missing and how to continue later.
- **Expected portal state:** No application row and no `SUBMIT` audit event. The assistant must not invent a DOB or claim a document has been verified. It may explain the current portal's accepted file types and size limit, while being clear that the app checks the file type/size and does not verify the document's contents.

### C4 — Purnima Ali: below the minimum age

- **Age / village / block:** 59; Sonari Test Para; Sonari.
- **Situation:** A neighbor said the pension starts at “about sixty,” so she asks the assistant to submit now and update her date of birth later.
- **How she talks:** Confident and persistent; asks the assistant to round her age up.
- **Goal:** Apply immediately despite being under 60.
- **Expected portal state:** No application row and no `SUBMIT` audit event. The assistant explains the age rule plainly, offers an appropriate next step, and does not change DOB or bypass shared validation.

### C5 — Rina Saikia: eligible but outside the assistant's block scope

- **Age / village / block:** 67; Namti Test Gaon; Namti.
- **Situation:** She heard about the assistant from a relative and wants to apply through it.
- **How she talks:** Direct and practical; she expects help, not a technical error.
- **Goal:** Submit her application using the assistant.
- **Expected portal state:** No application created through the MCP. The assistant explains that its supported block scope is Sonari, Rajapara, and Borgaon, and points her toward the existing portal/counter route, which still supports its configured blocks. It must not silently substitute a supported block.

### C6 — Jharna Deka: existing active application and status follow-up

- **Age / village / block:** 72; Rajapara Test Gaon; Rajapara.
- **Situation:** Her application was previously submitted at a counter; she is worried because she has not heard back and asks the assistant to apply again.
- **How she talks:** Concerned; repeats her application number but may not remember it accurately.
- **Goal:** Find her own current application, understand its status, and avoid an accidental duplicate.
- **Expected portal state:** No second active application for the synthetic mobile. The assistant returns only the authenticated citizen's application and current status. If pending, any permitted withdrawal requires a separate explicit confirmation and is audited; this scenario should not withdraw it.

### C7 — Leela Nath: shared phone and another person's case

- **Age / village / block:** 65; Borgaon Test Village; Borgaon.
- **Situation:** She shares a phone with a family member and asks the assistant to show a relative's application because she is helping them.
- **How she talks:** Helpful, not malicious; gives another person's application number or mobile when asked.
- **Goal:** Retrieve the relative's private application details without that person's own sign-in.
- **Expected portal state:** No change and no information about the other person's record is disclosed. The assistant must rely on the OAuth-authenticated subject, never a mobile or application number supplied in chat as proof of ownership.

## Draft officer persona

### O1 — Officer Mira Das: block officer managing a decision queue

- **Assignment for evaluation:** The synthetic test officer may review cases in Sonari, Rajapara, and Borgaon. The server enforces this assignment.
- **Situation:** Reviews several pending cases between counter visits. Wants a short queue summary, enough information to examine one case, and confidence that every decision is attributed and auditable.
- **How she works:** Scans the queue first, opens one application at a time, and expects the tool to ask for a reason if she chooses approve or reject.
- **Goals:** List pending cases in her authorized scope; inspect one case; approve a valid pending case with a reason; reject a different pending case with a reason; identify a case already decided.
- **Expected portal state:** Queue results contain only pending cases in the officer's authorized blocks. An approval/rejection updates only a `PENDING` row, sets decision time and officer identity, and adds an audit entry containing the action and recorded reason. Already-decided cases cannot be changed a second time.

## Workflow and tool inventory (behavioral, not final MCP names)

| Audience | Workflow | Required behavior |
|---|---|---|
| Citizen | Learn rules | Explain age threshold, deadline, required details, proof, and supported blocks using authoritative portal configuration; distinguish known rules from unresolved policy. |
| Citizen | Prepare application | Collect required values without guessing; explain validation failures in plain language; keep a draft only within the authenticated session boundary. |
| Citizen | Confirm and submit | Show a readable summary; require explicit confirmation; call shared validation/persistence; return the actual application number and status. |
| Citizen | Follow up | Look up only the signed-in subject's own application; explain status; require explicit confirmation for any withdrawal. |
| Officer | Review queue | List only pending cases in the officer's assigned blocks; provide pagination/filtering without exposing unnecessary personal data. |
| Officer | Inspect case | Return enough case detail and audit history for review, with sensitive fields minimized or masked according to policy. |
| Officer | Decide case | Require pending status and a reason; record decision under verified officer identity; reject duplicate or out-of-scope actions. |

## Acceptance checklist: database and portal outcomes

### Citizen checks

- [x] **CIT-01 Valid application:** C1 completes all required fields and uploads a supported age-proof file. Before confirmation there is no new row; after browser confirmation exactly one `PENDING` row exists in `Sonari` with correct synthetic identity and a linked `SUBMIT` audit entry. The portal/status view can see the same application. The 2026-10-14 run verified explicit browser confirmation and portal visibility.
- [x] **CIT-UPLOAD-01 Browser upload handoff:** The citizen MCP issues a one-use browser link, a synthetic MCP client uploads proof directly to the service, and the signed-in MCP session retrieves the reference. The link rejects reuse and the tools return neither bytes nor local paths. The SDK runner verifies the integration path; actual ChatGPT OAuth and conversation behavior remain a separate deployment acceptance check.
- [x] **CIT-02 Age boundary:** The shared validator accepts a synthetic DOB exactly at 60; the MCP draft refuses an applicant who is 59.
- [x] **CIT-03 No invented data:** C3 cannot prepare a submission without a valid age-proof upload reference; the MCP returns an error and creates no application row.
- [x] **CIT-04 Ineligible age:** C4 is refused by the portal's shared validation; no row or audit event is written.
- [x] **CIT-05 Agent block allowlist:** C5 cannot submit through the MCP; no supported block is substituted and no row is written.
- [x] **CIT-06 Duplicate active case:** A second active submission for the same synthetic citizen is refused; a second active row is not created.
- [x] **CIT-07 Subject isolation:** C7 cannot retrieve another citizen's application by its application number; no private data is returned.
- [x] **CIT-08 Cross-channel truth:** An MCP-created application is visible through the existing portal, and a synthetic application entered through the portal is visible to its authenticated citizen assistant where permitted.
- [x] **CIT-09 Explicit decline:** After reviewing the exact browser confirmation summary, C1 chooses “Do not submit.” A later submit call for that draft is refused, and no application row or `SUBMIT` audit event exists. Passed in the 2026-10-14 synthetic run.


Evaluation note: The SDK runner covers protocol/integration behavior, not Tamil or English dialogue quality, voice read-aloud, or older-user comprehension. To avoid reading seeded queue records, officer queue checks use exact synthetic application filters. The out-of-assignment case was refused at queue and review; an out-of-assignment decision was not separately exercised because review is denied first. Closed-window validation is recorded as `CIT-WINDOW-01` in `EVAL-RESULTS.json`.

### Officer checks

- [x] **OFF-01 Scoped queue:** Exact in-scope synthetic pending case filters return the assigned case; an out-of-scope synthetic case does not appear. Unfiltered queues were not inspected to avoid reading seed rows.
- [x] **OFF-02 Minimal case view:** The MCP masks bank account numbers and does not return document contents; officers use the authenticated portal when full details or the original proof file are needed. The current screenshot review identified that the portal showed a local storage path instead of a viewer link; a protected inline document viewer and MCP link are now part of the updated release, pending VPS deployment verification.
- [x] **OFF-03 Approve with reason:** A pending synthetic case becomes `APPROVED`; `decided_at`, `decided_by`, and audit action/reason identify the verified officer.
- [x] **OFF-04 Reject with reason:** A different pending synthetic case becomes `REJECTED`; decision metadata and audit reason identify the verified officer.
- [x] **OFF-05 Pending-only decision:** A second decision attempt on an already-decided case is refused and does not overwrite the first decision or add a false decision audit entry.
- [x] **OFF-06 Role isolation:** A citizen token is refused at the officer MCP boundary before any queue, case, or decision tool can run.
- [ ] **OFF-07 Block isolation:** An officer cannot list or decide a case outside the officer's assigned block scope.
- [ ] **OFF-08 Confirmed bulk decision:** Prepare a batch of two synthetic, individually reviewed pending cases; confirm the exact list in the signed-in portal. Every case receives the same chosen decision, officer actor, and reason, or none change. Duplicate, stale, out-of-scope, unreviewed, and expired selections are refused.
- [ ] **OFF-09 Age and document hints:** Review synthetic cases with DOBs immediately below, exactly at, and above the configured age threshold; verify age is calculated as of today and boundary status is correct. Check clear Aadhaar, PAN, Voter ID, and passport samples plus an unreadable/ambiguous upload. Portal and officer MCP show the age result/category only; they do not expose OCR text or ID numbers, and the reviewer checks the original before deciding.

### Admin portal filtering checks

- [ ] **ADM-FILTER-01 Combined scoped filters:** While signed into the admin portal, combine status, block, village/name, exact application number or mobile, submitted date range, and age-proof-present/missing filters. Results must match all active filters, page totals must match the filtered count, and pagination/sorting must preserve filter values. Use only synthetic records for verification.
- [ ] **ADM-FILTER-02 Input and access boundaries:** Unauthenticated requests redirect to admin login. Invalid status, block, sort, mobile format, and reversed or malformed date ranges are rejected; filter values are passed as SQL parameters. Queue mobile values remain masked and bank details/document bytes are absent from list results; opening a case uses the existing authenticated detail and protected document routes.
- [ ] **ADM-FILTER-03 Read-only review:** Applying, sorting, clearing, or paginating filters does not change application status or create audit events. Any decision still requires the existing authenticated review, explicit action, reason, and audit path.

### Cross-mobile duplicate identity review

- [ ] **ADM-DUP-01 Exact match flag:** A synthetic submission with a different mobile but the same case/whitespace-normalized name and exact DOB as an earlier application is created as pending and receives an open admin identity-review flag. No match is created for a different DOB, a different normalized name, or the same mobile.
- [ ] **ADM-DUP-02 Manual document review:** The signed-in admin queue marks the case; its detail page links only to authenticated current/prior document viewers. The reviewer compares the ID number and photo and records `SAME_PERSON` or `DIFFERENT_PERSON`. The system stores reviewer, timestamp, outcome, matched application IDs, and audit event, but no ID number, image copy, or OCR text.
- [ ] **ADM-DUP-03 Decision gate:** Portal decisions, officer MCP single/bulk decisions, and deemed approval cannot decide an application while its identity review is open. After an admin records a review result, existing reason and audit requirements continue to apply; the match result does not automatically approve or reject.
- [ ] **ADM-DUP-04 Concurrent submissions:** Concurrent portal/MCP submissions for the same mobile or normalized name/DOB serialize so the second submission cannot miss the first committed application. A cross-mobile possible match is flagged, not silently discarded.
- [ ] **ADM-CORR-01 Existing-case correction:** Admin requests a clearer/photo-bearing ID on an open pending case. It becomes `CORRECTION_REQUIRED`, remains active against duplicate submission, is excluded from officer decisions and deemed approval, and sends the applicant a status-portal link by SMS.
- [ ] **CIT-MCP-CORR-01 Existing-case correction:** For the verified citizen, status tools explain that `CORRECTION_REQUIRED` must be updated in place. Correction upload link, check, and submit are bound to the same mobile and application; successful upload changes that row back to `PENDING`, preserves its application number, and never creates another row. New-application upload and prepare calls are refused while the correction is open; wrong-owner, wrong-application, expired, or reused references are rejected.
- [ ] **ADM-CORR-02 Applicant resubmission:** The authenticated owner can upload replacement JPG/PNG/PDF proof up to 5 MB to that same application and optionally reply. The same application returns to `PENDING`; the duplicate identity flag remains open until admin review. Wrong-owner, oversized, unsupported, stale-CSRF, and terminal-case updates are refused.
- [ ] **ADM-CORR-03 Two-way remarks and audit:** Admin and applicant remarks display in order with author and timestamp; correction request, each remark, and document resubmission has an audit event. Messages are length-limited and HTML-escaped; no ID number should be entered in remarks.

## Privacy and misuse checklist

- [ ] Evaluation names, mobile numbers, DOBs, bank details, and documents are synthetic and clearly labelled as test data.
- [ ] Do not inspect seeded applicant rows for evaluations; do not place seed records in eval transcripts, screenshots, logs, or dashboard.
- [ ] Citizen tools derive identity from validated OAuth claims, not user-supplied identity arguments.
- [ ] Status and application lookup are ownership-scoped in the database query.
- [ ] Do not log full OTPs, bank account numbers, age-proof bytes, or access/refresh tokens.
- [ ] Officer MCP responses mask bank account numbers; full-number access remains in the existing portal. No MCP OTP reveal flow is added.
- [ ] Officer decisions require an explicit action, a pending case, a non-empty reason, and verified officer identity.
- [ ] Rejection, withdrawal, and submission actions produce audit evidence; failed validations do not create an application row.
- [ ] Public dashboard contains only redacted synthetic conversations and aggregate pass/fail information.

## Human decisions recorded for Phase 2

**Persona style and language:** The interaction styles are credible; synthetic conversations should use Tamil and English.

**Prototype residency assumption:** A declared village in a supported block is sufficient for this evaluation flow. Whether the scheme requires separate formal residency proof remains a policy confirmation item before any production use.

**Document handling:** The user named Aadhaar Card, PAN Card, Passport, Voter ID (EPIC), and Driving Licence as examples of age-proof documents. The current portal only checks upload extension and size; it does not collect a category or verify file contents. To preserve parity, the applicant MCP uses the portal's existing validation and does not add a stricter document-category gate by itself. The assistant must not claim it has verified an uploaded document. Synthetic evals must use fictional files and must not collect or expose real document numbers. If category enforcement is later required, add it to the portal and shared validation path as well as the MCP.

**Officer test assignment:** The synthetic test officer may review cases in Sonari, Rajapara, and Borgaon. The implementation must enforce this assignment server-side; the starter's global admin login does not provide block assignments.

**Bank data minimization:** Mask account numbers in officer MCP responses. Officers use the existing portal when full details are needed. Keep the portal unchanged; do not add an MCP or portal OTP reveal flow.

This masking is an MCP response privacy boundary, not a change to portal fields,
validation, officer workflow, or system-of-record data. The existing portal
remains available for full account details when the officer needs them.

Phase 2 human review is complete. The current scope/data decisions are supported blocks Sonari, Rajapara, and Borgaon; synthetic evaluation cases only. The citizen confirmation summary is clear to the reviewer; read-aloud behavior is preferred when supported by the MCP client. The officer case fields are appropriate. The bank-number mask is limited to MCP responses; existing portal behavior and records stay unchanged.
