# Google Form Submission Checklist

## Public endpoints

| Form field | Value | Current evidence |
|---|---|---|
| Public MCP Endpoint for Citizen | `https://citizen-mcp.moclo.in/mcp` | Rechecked 2026-10-15: protected-resource metadata returned HTTPS 200; unauthenticated `/mcp` returned 401, as expected for OAuth-protected access. |
| Public MCP Endpoint for Administrators | `https://officer-mcp.moclo.in/mcp` | Rechecked 2026-10-15: protected-resource metadata returned HTTPS 200; unauthenticated `/mcp` returned 401, as expected for OAuth-protected access. |
| Seva Setu Portal URL | `https://pension.moclo.in/` | Rechecked 2026-10-15: public HTTPS portal returned HTTP 200. |
| Eval dashboard URL | `https://pension.moclo.in/eval-dashboard` | Rechecked 2026-10-15: public HTTPS dashboard returned 200 and rendered the 20/20 synthetic protocol/integration report dated 2026-10-14. |

The bare citizen hostname `https://citizen-mcp.moclo.in/` returns `Not Found`
because the MCP service is mounted at `/mcp`, not at the web root. Opening
`https://citizen-mcp.moclo.in/mcp` directly in a browser may return `401`
because MCP clients must complete OAuth first; this is the expected protected
endpoint behavior.

## Before submitting

- [ ] Verify the private GitHub repository `Bhala003/sewasetu-assistant` exists
  (create it if needed) and add the requested collaborator. Push only the
  sanitized release snapshot in `sewasetu-assistant-sanitized.zip`; the
  development checkout's history includes `seed/seed.sql` and must not be
  pushed.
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
- [ ] Attach `sewasetu-assistant-sanitized.zip` to the application if requested.
  It preserves the earlier seed-free project history and includes the current
  source. Its nine-commit history and archive entries were checked for the seed
  file and production environment file. The earlier `sewasetu-assistant.zip`
  is safe by history path but predates the current code and evaluation.
- [ ] Share a temporary test-officer login only through the application form's
  private field, never in the repository, public dashboard, Loom, or chat.
- [ ] Record and link the Loom video (maximum 3 minutes) using `LOOM-SCRIPT.md`.

The portal, both protected-resource metadata endpoints, and both bare `/mcp`
routes were publicly rechecked on 2026-10-15. The MCP resource metadata routes
returned 200 and unauthenticated MCP routes returned 401, confirming the OAuth
boundary. The live dashboard rendered 20/20 synthetic protocol/integration
checks dated 2026-10-14. These checks do not cover the newly prepared admin
filters. Citizen and officer authenticated flows, browser confirmation,
officer/citizen outcomes, admin filter scenarios, and restart persistence still
need end-to-end verification on the hosted build.
