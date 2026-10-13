# Phase 1: Portal Map and Local Baseline

## System map

```text
Citizen browser
  -> Flask portal (app/app.py)
     -> PostgreSQL (applications, portal users, OTPs, audit, OAuth state)
     -> simulated SMS gateway (smsgw/app.py)

Officer browser
  -> same Flask portal (admin routes)
     -> PostgreSQL

OAuth client / AI client
  -> OAuth authorization server (app/oauth.py, registered as Flask blueprint)
     -> citizen or officer signs in and consents on the portal
     -> client receives scoped, audience-bound JWT access token

Scheduler container
  -> app/scripts/deemed_approval.py
     -> marks pending cases older than 15 days DEEMED_APPROVED
     -> writes audit entries and sends simulated SMS
```

The target applicant and officer MCP servers do not exist in this starter repository. They should be added as new agent-facing interfaces while keeping the existing portal and PostgreSQL records authoritative.

## Citizen journey and reusable logic

1. `/apply` collects a 10-digit mobile number and sends an OTP through the SMS gateway. A simple arithmetic CAPTCHA is also used.
2. `/verify` checks the most recent OTP and its configured five-minute validity.
3. `/form/1` through `/form/3` collect form details in the Flask session.
4. `/upload` accepts JPG, JPEG, PNG, or PDF files up to 5 MB and stores the uploaded age proof.
5. `/declaration` previews the form and displays validation issues before submission.
6. `handle_submission()` calls `validate_application()`, checks `active_application()` for an existing active case on the same mobile, and calls `create_application()` to persist the application and audit event.
7. The citizen can log in at `/status`, view only applications matching their authenticated mobile at `/application/<id>`, and withdraw a pending application.

Reusable rules and persistence functions in `app/app.py`:

- `parse_dob()` and `age_on()` parse DOB and calculate age.
- `validate_application(data, doc_path)` normalizes form values and checks required name/village/block/bank account, supported block, account and IFSC format, DOB, minimum age, proof document, and scheme deadline.
- `active_application(cur, mobile)` checks for an existing `PENDING`, `APPROVED`, or `DEEMED_APPROVED` application.
- `create_application(cur, mobile, cleaned)` inserts a `PENDING` record, creates a status portal account if needed, and writes a `SUBMIT` audit event. The caller commits the transaction.
- `write_audit(cur, app_id, action, actor, note)` records the actor, reason/note, action, and timestamp.

These functions are the first integration candidates for the applicant MCP. The MCP must still establish identity, gather/validate document bytes safely, manage the database transaction, and require a clear confirmation before creating the record.

## Officer journey and reusable logic

- `/admin` authenticates the configured departmental username/password.
- `/admin/dashboard` summarizes cases by status, pending cases older than the SLA, and pending volume by block.
- `/admin/applications` lists cases by status or mobile number; `/admin/application/<id>` shows a case and its audit trail.
- `/admin/approve/<id>` and `/admin/reject/<id>` call `_admin_decide()`.
- `_admin_decide()` updates only a `PENDING` case, records `decided_at` and `decided_by`, and writes an audit event with the supplied note.

`_admin_decide()` is coupled to the browser session and redirect/flash behavior. The officer MCP should reuse its decision invariants through a suitable shared service function or equivalent transaction, rather than pretending an MCP call has an admin browser session. Officer identity and block authorization need explicit enforcement in the MCP layer.

## Data and audit

`app/schema.sql` defines the schema; `seed/seed.sql` supplies the initial snapshot. Main tables:

- `applications`: application fields, current status, submission and decision metadata.
- `portal_users` and `otps`: citizen status login and OTP records.
- `audit_log`: application actions and their actors/notes.
- `oauth_keys`, `oauth_clients`, `oauth_requests`, `oauth_codes`, `oauth_refresh_tokens`, `oauth_program_tokens`: OAuth signing keys, clients, consent/authorization state, grants, and admin-issued program tokens.

The application and audit changes should be committed together. Personal and banking fields are sensitive; MCP responses and evaluation artifacts should expose only what the current user needs.

## Authentication and authorization foundation

`app/oauth.py` provides OAuth authorization-server metadata, dynamic client registration, authorization code with PKCE S256, token and refresh endpoints, revocation, JWKS, and program tokens. The portal has separate `citizen` and `officer` scopes. Tokens include `iss`, `sub`, `aud`, `scope`, and `role`; the documented subject forms are `citizen:<mobile>` and `officer:<username>`. Citizen sessions are capped at two hours and officer sessions at eight hours; access tokens are shorter-lived and refresh does not extend the absolute session.

The MCP endpoints must validate signature, issuer, audience, expiry, role, and scope. They must derive the acting subject from verified claims, never from a caller-provided identity field. The current OAuth data model has no explicit block assignment for officers; this is a design gap to resolve before officer MCP authorization is implemented.

## SMS behavior

`app/app.py` sends OTP and application notifications to `http://smsgw:8025` from configuration. The simulated gateway stores messages in process memory and presents delivered messages in its console/API after one to four seconds. It is suitable for local demonstrations, not persistent delivery or a production telecom integration. The app proxies its console/API through `/__gateway/`.

## Rules visible in the supplied code

- Minimum age: 60, calculated against the portal's Indian Standard Time date.
- Application window: configured through `scheme_deadline` in `app/config/app.ini` (currently 2026-10-31 23:59).
- Required fields include name, village, block, bank account, valid DOB, and age-proof document path.
- Block must be in the hard-coded `BLOCKS` list in `app/app.py`: Sonari, Rajapara, Dhemaji Pathar, Borgaon, Namti, Khelua.
- One active application per mobile number; withdrawn and rejected cases do not block another application.
- A pending case older than 15 days is deemed approved by the scheduled job.

These are code observations, not independent confirmation of current law or department policy. The Director's note says the benefit is Rs 250/month and residents aged 60+; the current validation code does not check residency or any income/financial condition. Do not add eligibility rules based only on assumptions; flag mismatches for human confirmation.

## Local run and database handling

The repository README gives the local command:

```powershell
$env:ADMIN_PASSWORD = "choose-a-local-test-password"
docker compose up --build
```

The portal is at `http://localhost:8000`; the status portal is `/status`; the admin login is `/admin`; the simulated SMS console is `/__gateway/`. PostgreSQL initializes from `app/schema.sql` and `seed/seed.sql` when its named `pgdata` volume is first created. Later starts reuse that volume. Do not remove the volume to reset the database without an explicit decision because that destroys local database state. The database service is not published on a host port in the provided Compose file; inspect it from inside the Docker network or use a temporary, deliberate local database client setup.

The initial Compose command could not start because Docker was absent. Docker Desktop was installed, and its CLI is available at `C:\Program Files\Docker\Docker\resources\bin\docker.exe` (the current PowerShell PATH does not yet include it). WSL and Virtual Machine Platform were enabled; a restart was required. After the subsequent restart, `wsl --status` reported default version 2, and the `docker-desktop` WSL distribution reached `Running`. The Docker engine reported client/server version 29.8.2. `docker compose up --build -d` then built and started all four services: `app`, `db`, `scheduler`, and `smsgw`. `pg_isready -U sewasetu -d sewasetu` reported that PostgreSQL was accepting connections. GET `http://localhost:8000/` returned HTTP 200 with title `Sewa Setu - Old Age Pension Portal`; GET `http://localhost:8000/__gateway/` returned HTTP 200 with title `PurvSMS Console`. No seeded applicant rows were inspected. Compose initialized its fresh local database volume from the provided schema and seed file as configured. The application runtime is available at `http://localhost:8000`; Compose is currently running. Use `docker compose stop` to stop services while preserving volumes; avoid `down -v`, which deletes local database and uploads.

## Findings to carry into deployment/security work

- `docker-compose.yml` has a fallback admin password (`change-me-before-deploying`) and fixed database credentials for the local Postgres service. Deployment must set strong unique secrets and must not publish them in repository history or artifacts.
- `app/config/app.ini` contains a fixed Flask session secret and database password. These are starter defaults and need a secrets-based deployment configuration before any public deployment.
- Compose publishes the portal on host port 8000, while Postgres and the SMS simulator are internal-only services. Preserve that boundary in deployment unless there is a deliberate, reviewed reason to change it.
- The SMS simulator keeps messages only in process memory and exposes its console/API through the portal proxy. Treat that as local/demo infrastructure; secure or disable the proxy before a public deployment if it can reveal OTPs or notifications.
- Current folder has no Git repository metadata (`git status` reports it is not a repository). The final private repository and zip requirement therefore needs an explicit version-control setup step, preserving meaningful implementation history from the start of tracked work.

## Phase 1 decisions and open items

- **Supported blocks:** User selected Sonari, Rajapara, and Borgaon, a strict subset of the six blocks currently listed in `app/app.py`. Enforce this allowlist for agent-created applications; the portal remains available for its full existing block list.
- **Evaluation data:** User chose synthetic cases only. Create fictional personas and test applications; do not inspect or use seeded application records in evaluations. Keep all evaluation artifacts free of seeded personal data.
- **Policy confirmation:** Confirm whether residency is checked outside this portal, whether any requirements beyond age 60 apply, and which age-proof document types are valid. The supplied validation requires a document but checks only file extension/size in the browser route.
- **Officer authorization:** The starter has one configured admin login and no officer-to-block mapping. Confirm how to represent the block officer identity and block scope for the assignment.

**Phase 1 runtime baseline:** Complete. All listed services started and the portal, gateway, and PostgreSQL readiness checks passed as recorded above. Evaluation remains synthetic-only; the seed was loaded automatically into the local baseline database but its applicant rows were not inspected or used for evaluation.
