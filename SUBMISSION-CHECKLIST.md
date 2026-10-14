# Google Form Submission Checklist

## Public endpoints

| Form field | Value | Current evidence |
|---|---|---|
| Public MCP Endpoint for Citizen | `https://citizen-mcp.moclo.in/mcp` | Protected resource metadata returned HTTPS 200; unauthenticated MCP access challenges for OAuth; hosted `/upload-form` returns HTTP 200. |
| Public MCP Endpoint for Administrators | `https://officer-mcp.moclo.in/mcp` | Protected resource metadata returned HTTPS 200; unauthenticated MCP access challenges for OAuth. |
| Seva Setu Portal URL | `https://pension.moclo.in/` | Public HTTPS portal returned HTTP 200. |
| Eval dashboard URL | `https://pension.moclo.in/eval-dashboard` | Public HTTPS dashboard returned HTTP 200 and includes the 19-check synthetic report. |

The bare citizen hostname `https://citizen-mcp.moclo.in/` returns `Not Found`
because the MCP service is mounted at `/mcp`, not at the web root. Opening
`https://citizen-mcp.moclo.in/mcp` directly in a browser may return `401`
because MCP clients must complete OAuth first; this is the expected protected
endpoint behavior.

## Before submitting

- [ ] Verify the private GitHub repository `Bhala003/sewasetu-assistant` exists
  (create it if needed), add the requested collaborator, and push reviewed
  commit `e82719b`. The local `origin` is configured; remote availability and
  push are not yet verified.
- [ ] Install the VPS's read-only deploy key, create the separate Git checkout,
  and follow `DEPLOYMENT.md` to run `deploy/update-vps.sh`; verify
  `https://citizen-mcp.moclo.in/confirm-application` returns HTTP 200.
- [ ] Reconnect the citizen MCP in Claude, complete OAuth with a synthetic
  citizen account, and confirm Claude sees the citizen tools.
- [ ] Use a synthetic age-proof file and verify submission stays uncommitted
  until the applicant reviews and confirms on the Sewa Setu confirmation page.
- [ ] Add the officer MCP separately and use it only on the exact synthetic
  case created above; verify its decision and reason in the portal.
- [ ] Confirm service restart does not lose portal data and that the public
  deployment remains available.
- [ ] Verify the collaborator can access the private repository.
- [ ] Attach `sewasetu-assistant.zip` to the application if requested. It
  contains a sanitized historical
  Git clone with the intended URL, but it predates the 2026-10-14 browser
  confirmation and evaluator updates; regenerate it from the reviewed, current
  source after committing and connecting the private repository.
- [ ] Share a temporary test-officer login only through the application form's
  private field, never in the repository, public dashboard, Loom, or chat.
- [ ] Record and link the Loom video (maximum 3 minutes) using `LOOM-SCRIPT.md`.

The four endpoint URLs above were publicly verified before the confirmation
compatibility update. The citizen and officer OAuth flows, browser confirmation
fallback, and officer/citizen conversation outcomes still require end-to-end
verification on the VPS. The local updated evaluator now passes 20 checks and
the local dashboard summary reflects that run. The hosted dashboard still has
the prior 19-check report until the current source is deployed.
