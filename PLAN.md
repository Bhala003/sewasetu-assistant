# Sewa Setu AI Assistant — Plan of Action

## Goal

Build and deploy two separate, standards-based MCP servers that let an AI client help a citizen apply for and follow up on an old-age pension, or help an authorized block officer review and decide cases. The existing Sewa Setu portal and its database remain the system of record. An AI-assisted action must obey the same scheme rules, authorization, and audit requirements as the corresponding portal action.

The Director’s note uses “Seva Setu” and “Guruvanchal”; the repository and written brief use “Sewa Setu” and “Purvanchal.” This plan follows the repository names for implementation, while leaving the discrepancy visible for you to confirm with the hiring team if needed.

## Working principles

- **Portal rules remain authoritative.** Reuse the existing validation and decision paths wherever possible. Do not implement a second, looser set of eligibility rules in an MCP server.
- **Separate identities and capabilities.** Citizen tools and officer tools have distinct endpoints and authorization. A citizen identity must never expose officer actions.
- **Ask before consequential actions.** The assistant can gather details and explain what is missing, but must show a clear summary and obtain the applicant’s confirmation before submitting. Officers must see the case and record a reason before deciding.
- **Minimize sensitive data.** Request only what the task needs, avoid logging bank details or age-proof contents, and never expose one person’s application to another.
- **Make errors recoverable.** Explain missing or invalid information in plain language, preserve progress where safe, and offer a clear next step.
- **Test outcomes in the system of record.** A successful chat response is not proof of success; verify the portal and database state.

## Admin filtering iteration

The first filtering pass stays inside the current portal and application model. It is a read-only, admin-session-protected GET view with combined filters for existing status, exact application number, partial applicant name, exact 10-digit mobile, configured block, partial village, submitted date range, and age-proof presence. Results use a fixed page size, stable allowlisted sorting, masked mobile display, and the existing protected detail/document routes.

Every filter is validated server-side and SQL values are parameterized. Status, block, and sort choices are allowlisted; invalid date ranges and malformed exact mobile searches fail closed. Filtering does not change case state, infer eligibility, bypass case review, or weaken the reason and audit requirements for decisions. Document category and age remain reviewer clues on the detail page; they are not treated as verified evidence or automatic outcomes.

The initial filtering pass deferred new officer/supervisor/auditor roles, portal block assignments, intermediate statuses, correction notifications, scheme-rule assessments, duplicate/fraud flags, saved views, and statistics until their data model, policy, and authorization rules were defined. The user has now defined a narrow duplicate-review rule and a `CORRECTION_REQUIRED` loop for unreadable or unsuitable proof. Their scope and acceptance checks are recorded below. Do not expose full bank numbers in queue results. See the pending admin filter and duplicate-review scenarios in `EVAL-PLAN.md` before treating filtering as verified.

## Phases and deliverables

### 1. Understand the portal and establish a safe baseline

**Work:** Map the existing citizen flow, officer flow, validation rules, database tables, audit trail, OAuth scopes, and SMS behavior. Run the project locally and record how to reset or inspect the development database. Identify the configured block list and decide which blocks are in scope for the agent.

**Deliverables:** A concise architecture map; a list of reusable functions and route behavior; a documented local run procedure; a written scope decision for supported blocks.

**Human judgment needed:** Confirm which blocks the hiring team expects to be in scope and whether all rules in the supplied code represent current policy. Decide whether the test environment may use the supplied seed data or should use synthetic records only.

### 2. Define personas, workflows, and acceptance criteria before implementation

**Work:** Create realistic citizen and officer personas, including language and literacy needs, device/shared-phone context, missing documents, corrections, uncertainty, and attempts to get around eligibility or role limits. Turn each persona into a concrete conversation goal and verifiable expected portal state. Include normal, edge, and adversarial scenarios.

**Deliverables:** Persona cards; a workflow and tool inventory for each MCP; an acceptance checklist describing expected database, audit, and portal outcomes; a privacy and misuse checklist.

**Human judgment needed:** You should author or substantially review the personas. This is where your understanding of how people actually ask for help matters most. Decide which failure modes deserve priority, what wording is respectful, and what counts as a usable conversation for an older applicant. Do not invent policy answers when the code or brief is ambiguous; mark them for confirmation.

### 3. Design the MCP contracts and authorization boundary

**Work:** Specify two independently addressable streamable-HTTP MCP servers: an applicant endpoint and an officer endpoint. Define the smallest useful set of tools, their input/output schemas, which token claims/scopes they require, which blocks they can access, and how errors are returned. Use the portal’s OAuth authorization flow for user identity and consent. Establish how a tool derives the subject from the verified token rather than trusting a mobile number or username supplied as an argument.

**Deliverables:** Tool contract document; auth and data-flow diagram; endpoint and deployment configuration; threat-model notes covering cross-user access, role confusion, replay, and sensitive data exposure.

**Human judgment needed:** Review the boundary between helpful automation and user control. Confirm whether the citizen assistant may submit only after an explicit confirmation, and whether the officer assistant may make decisions directly after presenting the case and collecting a reason. These choices affect consent, accountability, and evaluation expectations.

### 4. Implement the citizen MCP

**Work:** Implement tools to explain current scheme eligibility/rules, check application status for the signed-in citizen, guide collection of required details, identify missing or invalid fields, submit a confirmed application through the portal’s shared validation/creation logic, and support permitted follow-up such as withdrawal if appropriate. Restrict application to the selected blocks. Return clear, actionable validation messages without fabricating eligibility or status.

**Deliverables:** Applicant MCP endpoint; tool descriptions/schemas; integration with portal validation and persistence; audit entries for actions; safe handling of age-proof uploads or a documented supported upload path.

**Human judgment needed:** Try the flow as the personas, especially for older users, someone speaking indirectly, someone with uncertain DOB/bank details, and someone using a shared phone or kiosk. Decide whether the assistant’s explanations and confirmation step are understandable. Resolve any ambiguity about document handling and how to avoid exposing sensitive information in chat history.

### 5. Implement the officer MCP

**Work:** Implement separate officer tools to list authorized pending cases, retrieve the details needed for a decision, and approve or reject with a mandatory reason and an audit record under the authenticated officer’s identity. Enforce pending-only decisions and any block restrictions on the server side. Avoid returning unnecessary personal or banking data.

**Deliverables:** Officer MCP endpoint; officer tool schemas; role and block enforcement; verified audit trail; clear errors for already-decided or unauthorized cases.

**Human judgment needed:** Review what information an officer genuinely needs to assess a case, and whether reasons should follow a controlled list, free text, or both. Confirm which officer identity and block assignment model is valid for this exercise. Try decisions on real-looking cases and assess whether the tools support careful, accountable work.

### 6. Evaluate through a real MCP client and inspect actual outcomes

**Work:** Run the persona conversations through a real client configured against the deployed or local MCP endpoints. After each run, inspect the database and portal to verify application ownership, status, block, required fields, audit actor/reason, and absence of unauthorized changes. Include negative tests: underage applicant, closed window, duplicate active application, missing proof, wrong role, cross-user status lookup, non-pending decision, and unsupported block. Record failures and fix them before rerunning.

**Deliverables:** Repeatable eval scripts or runbook; conversation transcripts with sensitive values redacted; database assertions; pass/fail results and short notes on changes made in response.

**Human judgment needed:** Review failures rather than optimizing only for a high pass rate. Decide whether a pass is genuinely safe and useful, whether a model misunderstanding exposes a design weakness, and whether evaluation scenarios reflect likely users. Keep expected outcomes independent of the implementation so the eval does not merely confirm its own assumptions.

### 7. Publish the eval dashboard and prepare the deployment

**Work:** Add `/eval-dashboard` with persona summaries, scenario goals, redacted conversations or excerpts, checks performed, pass/fail results, and lessons learned. Configure the public portal URL, OAuth issuer, HTTPS, secrets, database persistence, uploads, scheduler, and the two MCP endpoints. Keep the service available through the evaluation window and verify it from an external MCP client.

**Deliverables:** Live portal and MCP endpoints; `/eval-dashboard`; operational notes for restart and backup; a private `sewasetu-assistant` repository with history and requested collaborator access; repository zip including `.git`.

**Human judgment needed:** Choose and control the cloud account, domain, budget, credentials, and access grants. Review what evaluation details can safely be public. Do not put real applicant data, passwords, access tokens, or private keys in the dashboard, source history, Loom, or zip. Personally verify the deployment URL and access before sharing it with the hiring team.

### 8. Communicate the work

**Work:** Write the one-page design note around the three decisions that mattered most and the decision you would revisit with more time. Record a Loom of no more than three minutes showing the working citizen and officer flows, the two MCP designs, the personas/evals, and what changed because of evaluation results.

**Deliverables:** Design note; concise Loom; submission checklist containing portal URL, both MCP endpoint URLs, officer test login, dashboard URL, private repo details, and zip.

**Human judgment needed:** Tell the story in your own voice. Be candid about limitations and distinguish demonstrated behavior from planned behavior. Verify that the officer login is temporary/test-only and share it through the application form rather than publishing it in the repository or dashboard.

## Suggested order of implementation

1. Map portal rules and confirm block scope.
2. Draft personas and acceptance checks.
3. Define tool contracts and identity boundaries.
4. Build the citizen path end to end, then the officer path.
5. Run evals, inspect real stored outcomes, and fix failures.
6. Publish the dashboard and deploy.
7. Prepare the design note, Loom, and submission package.

This order gives you an early, concrete end-to-end citizen result while making the officer capability a separately authorized design. It also brings evaluation forward enough to influence implementation rather than merely document it.

## Human intervention: where it matters most

The highest-value human input is not typing boilerplate. It is:

1. **Policy and scope:** Confirm authoritative scheme rules, supported blocks, document expectations, and decision boundaries when code and brief do not settle them.
2. **User reality:** Make personas and conversations believable; judge whether older people can understand the assistant, correct it, and retain control of consequential actions.
3. **Accountability:** Decide what consent, confirmation, officer reason, and audit evidence are required for each action.
4. **Evaluation quality:** Challenge the test cases, inspect failures, and independently verify database outcomes rather than trusting the model’s self-report.
5. **Sensitive release decisions:** Control credentials, hosting, access, public dashboard contents, and what you demonstrate to the hiring team.

Routine implementation—scaffolding MCP servers, translating settled rules into schemas, writing database assertions, generating redacted reports, and assembling deployment configuration—can be assisted by coding tools. You remain responsible for reviewing changes that affect permissions, eligibility, personal data, or real decisions.

## Definition of done

- Citizen and officer MCP endpoints are separate and usable by a real streamable-HTTP MCP client.
- The citizen assistant can guide and submit a valid in-scope application with explicit user confirmation; invalid or out-of-scope applications are refused by shared portal validation.
- The signed-in citizen can only access their own application information.
- The officer assistant can list and inspect authorized cases and record approve/reject decisions with a reason and authenticated officer identity.
- Actions and resulting state are visible in the existing portal and correctly represented in the database and audit log.
- Persona evals include successful and adversarial cases, and their stored outcomes are checked independently.
- `/eval-dashboard` accurately presents the evals without leaking real personal data or credentials.
- Deployment remains available for the evaluation period, and the submission materials are complete.

## Phase review and execution protocol

Before work begins on each numbered phase, we will do a short review of that phase in this file: scope, deliverables, dependencies, and the human decisions called out there. Then we will execute the phase, record evidence and unresolved decisions, and only move to the next phase when its required outputs are complete or any explicit dependency is recorded. If a new finding requires changing scope, update this plan before proceeding.

The review is a checkpoint, not a second approval gate for routine implementation. I will ask you for input when the phase reaches a decision this plan assigns to you, especially policy, user experience, accountability, privacy, deployment, or release choices. I will keep progressing on independent work while those decisions are pending.

### Current phase status

- **Phase 1 — complete.** Static architecture and rule map are in `ARCHITECTURE.md`. Your decisions are synthetic-only evaluation data and the supported block subset Sonari, Rajapara, and Borgaon. Compose started `app`, `db`, `scheduler`, and `smsgw`; PostgreSQL readiness passed; portal and SMS gateway returned HTTP 200. Seeded applicant rows were not inspected or used for evaluation.
- **Phase 2 — complete.** Personas, workflows, acceptance checks, and privacy/misuse cases are in `EVAL-PLAN.md`. Decisions recorded: credible persona styles; Tamil and English eval conversations; declared village in a supported block for this prototype (formal residency policy remains unresolved for production); listed age-proof examples are guidance only and do not add an agent-only rule; synthetic officer covers Sonari, Rajapara, and Borgaon; officer MCP masks bank numbers while the unchanged portal remains available for full details. Citizen submission requires explicit confirmation; officer decisions require a presented case and a recorded reason.
- **Phase 3 — complete.** `MCP-CONTRACTS.md` defines separate applicant and officer resources, tools and schemas, token audiences/scopes, subject derivation, block restrictions, browser confirmation, upload, error handling, data flow, and threat controls. The citizen MCP uses a short-lived confirmation page so submission works with clients that do not support MCP form elicitation. Implementation verification remains in Phases 4–5.
- **Phase 4 - implementation complete; browser upload adapter evaluated locally and verified on the VPS.** `app/citizen_mcp.py` exposes the citizen Streamable HTTP endpoint with portal OAuth discovery, audience/role/scope checks, applicant-owned status, the three-block restriction, uploads, explicit submission confirmation, and shared portal validation/create/withdraw/audit logic. A one-use, 15-minute upload link lets MCP clients without multipart upload tools send the file directly through a browser page. The citizen MCP also presents a short-lived confirm/decline page that must be explicitly accepted before submission. User confirmed the summary is clear and prefers read-aloud where supported; actual Tamil/English and voice comprehension remain part of conversational evaluation. The new upload route returned HTTPS 200 on the hosted citizen service; authenticated ChatGPT interaction remains to be verified.
- **Phase 5 - implementation complete; technical decisions verified in Phase 6.** `app/officer_mcp.py` provides the separate officer endpoint, assigned-block queue and case access, masked data, reviewed-case requirement, and approve/reject with a required reason. The 2026-10-13 synthetic evaluation confirmed approval, rejection, repeat-decision refusal, masked data, audit actor/reason, and out-of-scope block denial.
- **Phase 6 - protocol/integration evaluation passed; conversational review remains.** `app/scripts/eval_phase6.py` uses the official MCP Python SDK 2.x Streamable HTTP client. The 2026-10-14 run passed 20 synthetic checks, including explicit browser confirm/decline, duplicate prevention, invalid inputs, wrong-role and cross-citizen isolation, closed-window shared validation, officer decisions and block isolation, both portal/MCP visibility directions, and exact portal/database/audit results. Results are in `EVAL-RESULTS.json`, the public-safe dashboard summary is in `app/eval_results_public.json`, and run procedure/limits are in `EVAL-RUNBOOK.md`. The first rerun exposed missing browser consent in two evaluator scenarios; the runner was corrected and the complete rerun passed. No seed applicant rows were read. Tamil/English LLM conversation quality and voice read-aloud were not tested by this SDK runner.
- **Phase 7 - hosted build verified; authenticated end-to-end acceptance and repository handoff remain in progress.** The user reports all Compose services running on the Hostinger KVM 1 VPS, with loopback bindings for ports 18000-18002. The user verified all three subdomains resolve to `187.127.189.10`; portal, eval dashboard, authorization-server metadata, and both protected-resource metadata endpoints return HTTPS 200. A fresh external check confirms the citizen `/upload-form` page returns 200 and the public dashboard includes `CIT-UPLOAD-01`; direct unauthenticated MCP access returns 401 as expected. The current public endpoints and four form values are listed in `SUBMISSION-CHECKLIST.md`. Authenticated OAuth from Claude/ChatGPT, citizen submission, officer review/decision, portal/audit confirmation, and restart persistence on the VPS remain to be demonstrated against the current build. The hosted dashboard was last verified with 19 redacted synthetic checks; the current local dashboard serves the updated 20-check report. The development checkout tracks `seed/seed.sql` in its baseline history despite the ignore rule; its remote was removed to prevent accidental publication. Do not push commits `e82719b` or `ef9b63b`. The previous `sewasetu-assistant.zip` has a seed-free Git history but predates the current updates. The new `sewasetu-assistant-sanitized.zip` retains that safe nine-commit history with the current source and was verified to contain no seed or production environment file. The GitHub repository, push, VPS deployment, and live acceptance remain pending.
- **2026-10-15 Phase 7 execution update:** The `bulk-age-document` ZIP was extracted into a separate release directory. The existing `.env.production` was copied with mode 0600, Compose configuration validated under project `sewasetu`, and an 11 MB database dump was saved at `/root/sewasetu-before-bulk-age-20261015.dump`. All six application services were shown `Up`; the portal returned local HTTP 200, and the portal plus citizen/officer protected-resource metadata returned public HTTPS 200. Bundled Caddy failed to bind port 80 because the existing host proxy owns it; this did not stop the application services or public routes. The next ZIP adds a Compose profile so Caddy is opt-in in host-proxy mode. The admin-filtering ZIP has been reviewed and prepared, but transfer/deployment and its acceptance checks are still pending. The current hosted dashboard content has not yet been fetched after this deployment. Git remains deferred per the user's earlier explicit choice; no push occurred.
- **2026-10-15 public endpoint recheck:** Read-only external HTTPS checks returned 200 for `https://pension.moclo.in/`, the evaluation dashboard, and both citizen/officer protected-resource metadata endpoints. Direct unauthenticated requests to both `/mcp` endpoints returned 401, the expected OAuth challenge. The live dashboard rendered 20/20 synthetic protocol/integration checks dated 2026-10-14. These results verify endpoint availability and the public report only; they do not verify authenticated client flows or the pending admin-filtering scenarios.
- **Phase 8 - reviewed; submission materials drafted.** `DESIGN-NOTE.md`, `LOOM-SCRIPT.md`, and `SUBMISSION-CHECKLIST.md` are ready for human review. The Loom recording, ChatGPT citizen/officer walkthrough, private repository creation, and final credential handoff remain incomplete.

### Phase 7 review — repeatable Git deployment (2026-10-14)

- **Current state at review:** The VPS is running the ZIP-based Compose deployment at
  `/root/sewasetu`; the local `main` branch had no remote configured.
- **Plan fit:** Replace recurring ZIP transfers with a private Git source and
  an auditable VPS pull/build/restart procedure, while retaining the running
  `sewasetu` Compose project identity and its named database volume.
- **Changes prepared:** `.gitignore` now excludes deployment ZIP variants;
  `deploy/update-vps.sh` refuses a dirty checkout, fast-forward pulls, validates
  Compose, rebuilds app services, and updates the existing named project.
  `DEPLOYMENT.md` documents read-only deploy-key setup, a separate initial Git
  checkout, and the production environment file handoff.
- **Progress since review:** The 2026-10-14 synthetic evaluation passed 20/20.
  The original development history was found to track `seed/seed.sql`; its
  remote was removed, and no push was made. The earlier ZIP's Git history was
  checked by path only and contains no seed path; the updated release package
  preserves its nine-commit history and adds the current source. The seed file
  itself was not opened.
- **Acceptance still pending:** Confirm the private repo is available, push
  only the sanitized snapshot, install the read-only deploy key, pull and run
  the update script on the VPS, and verify service health and all four public
  URLs. The new hosted build is not verified.

### Phase 7 review — ZIP roll-forward and admin filtering (2026-10-15)

- **Scope:** Deploy the reviewed admin-filtering iteration together with the
  current document-review, age/document hint, and confirmed bulk-decision
  changes. Preserve the existing Hostinger deployment and the four public
  submission endpoints.
- **User-directed deployment method:** The user explicitly set aside Git
  deployment and chose ZIP/SCP. This supersedes the 2026-10-14 Git deployment
  proposal for this release; no Git push is authorized by this phase review.
- **Security and continuity gates:** Build in a separate release directory;
  reuse the existing `.env.production` with mode 0600; keep Compose project
  name `sewasetu`; take a fresh database dump before `up`; do not remove or
  recreate database/upload volumes; retain host Nginx on ports 80/443; omit
  bundled Caddy from host-proxy deployments.
- **Acceptance checks:** Compose configuration is valid; application services
  are healthy; portal and both protected-resource metadata endpoints return
  HTTPS 200; dashboard is reachable and accurately reflects only completed
  evaluations; unauthenticated MCP calls continue to require OAuth. Admin
  filtering checks remain pending until run against synthetic records.
- **Release candidate:** `sewasetu-vps-release-2026-10-15-admin-filtering.zip`.
- **Status:** Review complete; candidate prepared. Deployment and public
  acceptance checks are the next Phase 7 execution steps.

### 2026-10-14 compatibility finding

Claude connected and discovered all eight citizen tools, but its client did not
declare MCP form elicitation support. Its submission attempt therefore stopped
before creating an application. The citizen submission flow now includes a
short-lived browser confirmation page that displays the exact prepared summary;
only an explicit applicant click allows `submit_application` to commit. The
synthetic evaluator and contracts were updated for this flow. The updated
20-check local evaluation passed on 2026-10-14. The new build is not deployed
to the VPS yet, so hosted submission and conversational behavior remain
unverified.

### Phase 4 review — Claude confirmation compatibility (2026-10-14)

- **Scope:** Fix the citizen submission blocker reported by Claude while
  preserving portal eligibility rules, the supported block allowlist, and the
  requirement for explicit applicant consent.
- **Deliverables:** A client-independent confirmation step, a readable summary
  containing the same masked fields as before, no application write before
  consent, unchanged shared validation and portal persistence, and an updated
  deployment package.
- **Dependency/finding:** Claude connected and discovered the citizen tools but
  did not declare MCP form elicitation. The failed attempt reported no
  submission. The previous elicitation-based step could not complete in this
  client.
- **Design decision:** Use a short-lived Sewa Setu browser page. The applicant
  explicitly chooses confirm or do not submit; only confirmation permits the
  assistant's subsequent submit call to create the application. This relies on
  the user's earlier decision that the summary is clear and read-aloud is
  helpful where available; no new policy or eligibility decision is needed.
- **Phase 6 review before rerunning evaluation:** Exercise confirm and decline
  actions with synthetic data, verify application and audit outcomes in the
  portal/database, and rerun the existing negative and officer checks. Update
  the public dashboard only with evidence from the rerun. Human review remains
  necessary for Claude's actual link handoff and older-user comprehension.

### Phase 7 update — VPS reboot recovery and restart policy (2026-10-18)

- The VPS rebooted on 2026-10-16. The production app containers had no restart
  policy, so they remained stopped while host Nginx continued returning 502.
  The app exited cleanly and was not marked OOM-killed; the scheduler and SMS
  gateway exited with code 137.
- The user restarted the existing `sewasetu` Compose project without rebuilding
  or removing volumes. All six core containers returned to `Up`; portal and
  citizen/officer protected-resource metadata returned public HTTPS 200.
- `docker-compose.prod.yml` now sets `restart: unless-stopped` on db, app,
  citizen MCP, officer MCP, scheduler, and SMS gateway. This change still needs
  to be deployed and its resulting container restart policies checked on the
  VPS. Caddy remains opt-in because host Nginx owns ports 80/443.
- Added `deploy.sh` for both ZIP releases and Git checkouts. It validates
  Compose, makes a private pre-deploy database dump when the persistent volume
  exists, applies the release without removing volumes, and checks local
  service endpoints and restart policies. Server-side deployment is pending.

### Phase 7 review — cross-mobile identity match review (2026-10-30)

- **User-defined match rule:** Compare exact applicant name after case and
  whitespace normalization plus exact date of birth, and only flag when the
  earlier application uses a different mobile number. Search prior
  applications regardless of their current status. This is a possible-match
  signal, not an automatic duplicate finding or rejection.
- **Human review:** Keep the new application pending and show the current and
  prior protected document links to the signed-in admin. Require the admin to
  compare the identification number and photo on the uploaded documents and
  record only `SAME_PERSON` or `DIFFERENT_PERSON`; do not store extracted ID
  numbers, photos, or OCR text. Do not allow a portal, officer MCP, bulk, or
  deemed-approval path to decide the application while the review is open.
- **Correction loop:** If proof is missing, unclear, or unsuitable for the
  photo-ID comparison, the admin may move the existing pending application to
  `CORRECTION_REQUIRED` with instructions. The applicant signs into the
  ownership-checked status portal, uploads replacement proof, and can exchange
  remarks with the admin. The upload returns that same active application to
  `PENDING`; it does not create a second application. Requests, remarks, and
  resubmissions are timestamped and audited. No decision or deemed approval is
  allowed while correction is requested.
- **Release work:** Add an additive migration, serialized cross-channel
  submission checks, admin queue/dashboard flags, an audited review action, and
  the decision gates. Deployment and synthetic acceptance checks remain
  pending; the deployment script takes a database backup before migration.
