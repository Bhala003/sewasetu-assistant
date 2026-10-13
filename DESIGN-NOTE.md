# Sewa Setu Agent Access: Design Note

## Three decisions that shaped the implementation

**1. Keep the portal authoritative.** Citizen and officer assistants use separate
OAuth-protected MCP endpoints, with different audiences, roles, scopes, and
server-side block restrictions. The MCP calls the portal's shared validation,
application, and decision logic; PostgreSQL remains the system of record. An
application created through either route is visible through the portal and is
recorded in its audit trail.

**2. Require deliberate confirmation for consequential actions.** The citizen
path gathers missing fields instead of inventing them, validates the completed
draft with the portal, presents a summary, and submits only after explicit
confirmation. The officer path requires the officer to inspect a pending case
before deciding and records the approve/reject reason against the authenticated
officer. It does not widen block access based on a tool argument.

**3. Treat document handling and officer data as privacy boundaries.** The
citizen MCP never accepts document bytes as model-visible tool arguments. It
issues a short-lived, one-use browser upload link; the applicant uploads
directly to the service, then the same signed-in citizen retrieves an opaque
reference. Officer MCP responses mask bank and mobile values; the unchanged
portal remains the route for full details when needed.

## What evaluation changed

The synthetic integration run exposed an ambiguous application-number lookup;
the allocator was changed to check candidate numbers under a transaction lock,
and assertions now pair the generated application number with the synthetic
mobile. The run now passes 19 checks, including the browser upload path,
one-use enforcement, shared eligibility validation, role and subject isolation,
officer decisions, audit records, and portal/MCP visibility in both directions.

## Limitations and next decisions

The local synthetic suite does not establish Tamil or English conversational
quality, read-aloud behavior, or usability for older applicants at a shared
kiosk. The hosted OAuth flow, ChatGPT citizen submission and officer decision,
and restart persistence still require end-to-end acceptance. Formal residency
proof is unresolved. The portal checks document presence, extension, and size,
not authenticity or contents. The current prototype's temporary MCP upload and
draft references are process-local and are invalidated by a service restart;
production scaling would require shared TTL storage. These are the first
decisions to revisit before any real public-service rollout.
