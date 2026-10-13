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

- [ ] Add the citizen MCP in ChatGPT Developer mode and complete OAuth with a
  synthetic citizen account.
- [ ] Confirm ChatGPT sees the citizen tools, uploads a synthetic age-proof
  file through the browser link, and submits only after explicit confirmation.
- [ ] Add the officer MCP separately and use it only on the exact synthetic
  case created above; verify its decision and reason in the portal.
- [ ] Confirm service restart does not lose portal data and that the public
  deployment remains available.
- [ ] Create the private GitHub repository `Bhala003/sewasetu-assistant`, add
  the requested collaborator, and verify access. The current ZIP has clean Git
  history and the intended remote URL, but repository creation/invitation is
  still pending a connected GitHub account.
- [ ] Attach `sewasetu-assistant.zip` to the application if requested. It
  contains the sanitized `.git` history and excludes `seed/seed.sql`.
- [ ] Share a temporary test-officer login only through the application form's
  private field, never in the repository, public dashboard, Loom, or chat.
- [ ] Record and link the Loom video (maximum 3 minutes) using `LOOM-SCRIPT.md`.

The endpoints are publicly deployed, but ChatGPT OAuth and the officer/citizen
conversation flows have not yet been verified in the user's ChatGPT account.
