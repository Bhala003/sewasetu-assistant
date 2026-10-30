# Deployment preparation

This prototype is prepared for a single Linux VM with Docker Compose and a
DNS-controlled domain. For the current `moclo.in` deployment candidate, use
dedicated subdomains so the existing store's apex and `www` records remain
untouched:

- Portal: `https://pension.moclo.in/`
- Citizen MCP: `https://citizen-mcp.moclo.in/mcp`
- Officer MCP: `https://officer-mcp.moclo.in/mcp`
- Evaluation page: `https://pension.moclo.in/eval-dashboard`

These endpoints were deployed and externally checked on 2026-10-13: the portal,
dashboard, OAuth discovery, and both protected-resource metadata URLs returned
HTTPS 200, and unauthenticated MCP requests returned the expected 401 challenge.
The VPS's existing Nginx proxies the services to loopback-only container ports.
Do not start bundled Caddy or stop/replace the store's web server.

`docker-compose.host-proxy.yml` publishes the portal and MCP containers only
on loopback ports 18000â€“18002. Start the named app services without the `caddy`
service; the new Nginx vhosts will proxy those hosts to the loopback ports.

The VPS inspection on 2026-10-13 found Nginx already listening on ports 80 and
443. `deploy/nginx-host-proxy.conf.example` adds only three new port-80 virtual
hosts; it does not replace the store's existing site file. It needs to be
installed after the subdomain DNS records exist and after the app containers
are listening on loopback ports, then validated before requesting TLS.

The live addresses are listed at the top of this document. Recheck them after
any DNS, proxy, OAuth, or application deployment change.

## Human-controlled prerequisites

1. For a new host, confirm its operating system, capacity, and public listeners.
   Install Docker Engine and Compose with
   `bash deploy/install-docker-ubuntu24.sh`. The script checks for conflicting
   packages and stops without removing them.
2. Keep the current apex/`www` DNS records and Nginx site files intact. The
   ecommerce site's root domain currently resolves to this VPS IP.
3. Configure DNS A records `pension`, `citizen-mcp`, and `officer-mcp` to the
   selected VPS IP. The current deployment resolves all three to
   `187.127.189.10`; do not change the apex or `www` records.
4. Copy `deploy/.env.production.example` to `.env.production` in the workspace
   root. Replace every example host and secret. Generate three independent
   random values for `POSTGRES_PASSWORD`, `ADMIN_PASSWORD`, and `SECRET_KEY`.
   Keep `.env.production` out of Git, screenshots, Loom, and the eval page.
5. Confirm the officer username/password are temporary evaluation credentials
   before sharing them with the hiring team.

This handout uses a simulated SMS gateway, not a real telecom provider. In the
hosted demo, its OTP console is available only to a signed-in department
officer. This supports synthetic evaluation; a real public service needs an
approved SMS provider and operational controls before accepting real applicants.

## Deploy a release on the server

Copy the release ZIP to the VPS, extract it into a new release directory, and
copy the existing `.env.production` into the extracted `sewasetu-vps-release`
directory with mode `0600`. From that directory, run:

```sh
./deploy.sh
```

The script validates the production Compose configuration, starts PostgreSQL
if needed, and saves a private custom-format database dump under
`/var/backups/sewasetu` whenever the existing `sewasetu_pgdata` volume is
present. It then builds and starts only the app services, checks the portal,
evaluation dashboard, and both MCP metadata endpoints on loopback, and confirms
each core container has the `unless-stopped` restart policy. If a pre-deploy
backup or endpoint check fails, inspect the message and service status before
retrying. The script does not remove volumes, change Nginx, or start bundled
Caddy. Copy database backups off the VPS securely and test restoration before
relying on them. It applies idempotent SQL migrations from `app/migrations/`
after the backup and before starting the updated app services.

The production override removes the portal and MCP host-port bindings, then the
host-proxy override binds them to `127.0.0.1:18000` through `18002`. Nginx
proxies to those loopback addresses. PostgreSQL, uploads, and application logs
use named Docker volumes. The deemed-approval scheduler remains enabled.
The production override sets `restart: unless-stopped` for PostgreSQL, the
portal, both MCP services, the scheduler, and the SMS gateway. Docker will start
these services again after a VM or Docker daemon restart. A service explicitly
stopped by an operator remains stopped until it is started again. The bundled
Caddy service has its own restart policy but stays opt-in when host Nginx owns
ports 80/443.

For a fresh server, Compose initializes an empty database from `app/schema.sql`.
The local `seed/seed.sql` contains operational applicant records and is excluded
from Git and deployment archives. Create only fictional test records through
the portal or MCP. On a server with an existing database volume, changing
`POSTGRES_PASSWORD` in the environment does not rotate the password stored in
PostgreSQL; rotate the database role explicitly before changing that value.

For the observed Nginx host proxy, after DNS A records resolve and app containers
are running, install the new vhost file without replacing an existing file,
validate Nginx, then reload it:

```sh
test ! -e /etc/nginx/sites-available/sewasetu-assistant && test ! -e /etc/nginx/sites-enabled/sewasetu-assistant || { echo 'sewasetu-assistant Nginx path already exists; inspect before proceeding'; exit 1; }
install -m 0644 deploy/nginx-host-proxy.conf.example /etc/nginx/sites-available/sewasetu-assistant
ln -s /etc/nginx/sites-available/sewasetu-assistant /etc/nginx/sites-enabled/sewasetu-assistant
nginx -t && systemctl reload nginx
```

Only after those HTTP hosts route correctly should TLS be issued for the three
subdomains with the server's Certbot/Nginx integration. Do not include
`moclo.in` or `www.moclo.in`; the store's vhosts remain outside this app's
certificate setup. Docker's official Ubuntu install instructions are at
[docs.docker.com/engine/install/ubuntu](https://docs.docker.com/engine/install/ubuntu/).
This stack publishes only loopback service ports; do not alter the store's
firewall rules as part of this deployment.

## Verify the deployment

From a network outside the VM, verify:

1. Portal home and `/eval-dashboard` return HTTPS 200.
2. Portal `/.well-known/oauth-authorization-server` returns the public HTTPS
   issuer and endpoint URLs.
3. Citizen and officer `/.well-known/oauth-protected-resource/mcp` metadata
   return HTTPS 200 and advertise their public MCP resource URLs.
4. An unauthenticated MCP tool request is denied, and an MCP client can complete
   OAuth with the portal issuer and connect to each protected endpoint.
5. A synthetic application submitted through the citizen MCP appears in the
   portal; an authorized synthetic officer can review and decide only assigned
   blocks, with an audit entry visible in the portal.
6. Restart the Compose stack and confirm database, upload, certificate, and
   scheduler state persist as expected.

## Git-based VPS updates

Use the private `Bhala003/Bharath-Fellowship-application` GitHub repository as
the source for code updates. Give the VPS a repository-scoped, read-only GitHub
deploy key; keep its private key on the VPS and add only the `.pub` key in the
repository's Deploy keys settings. Keep `.env.production` on the VPS and out of
Git. Git fast-forward pulls preserve the repository's existing commit history;
they do not squash or rewrite it.

After creating the private GitHub repository, generate the key on the VPS and
add the displayed public key under the repo's **Settings → Deploy keys**. Leave
write access disabled:

```sh
ssh-keygen -t ed25519 -C sewasetu-vps-readonly -f /root/.ssh/sewasetu_assistant_readonly
cat /root/.ssh/sewasetu_assistant_readonly.pub
```

For the first Git checkout on the current VPS, retain the existing ZIP release
as a rollback copy. Clone into a separate directory and copy
the production environment file without printing its contents:

```sh
GIT_SSH_COMMAND='ssh -i /root/.ssh/sewasetu_assistant_readonly -o IdentitiesOnly=yes' \
  git clone git@github.com:Bhala003/Bharath-Fellowship-application.git /root/sewasetu-git
install -m 0600 /root/sewasetu/.env.production /root/sewasetu-git/.env.production
```

The update script fixes the Compose project name to `sewasetu`, which is the
name used by the running deployment and its named volumes. Run it from the
checkout after each local push:

```sh
cd /root/sewasetu-git
bash deploy/update-vps.sh
```

The update script refuses to deploy a dirty checkout, fast-forward pulls the
current branch, then calls `deploy.sh` for the same backup, Compose, restart
policy, and loopback endpoint checks used by ZIP releases. It does not remove
volumes. Keep the existing Nginx proxy and run the external URL checks below
after each update. Never use `docker compose down -v` for this deployment.

## Backup and operations

- Back up PostgreSQL with `docker compose --env-file .env.production -f docker-compose.yml -f docker-compose.prod.yml exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"' > sewasetu-backup.dump`.
  Store backups encrypted outside the VM and test restoration before relying on
  them. The dump may contain personal records if real use is ever enabled; keep
  it private.
- Back up the Docker `uploads` volume separately. Do not publish uploaded
  documents or add them to Git.
- The additive identity-review/correction migration creates only review and
  remark metadata; uploaded replacement files remain in the existing uploads
  volume and are not included in Git.
- Review `docker compose ps` and service logs after deploy. Logs may contain
  operational identifiers; inspect and redact before sharing.
- Confirm the production containers have `unless-stopped` restart policies so
  the app stack returns after a VM reboot. Keep host Nginx as the public proxy.
- Deploy code updates with the same production Compose command, then verify all
  four public paths again. Keep a rollback image or VM snapshot before updates.
- The local eval runner writes its raw report under `/tmp` inside the app
  container. The public dashboard uses the separately curated
  `app/eval_results_public.json`, which excludes application IDs and personal
  fields.

## Current release state

The user reports the app is deployed on their Hostinger KVM 1 VPS, with the ecommerce site still served on the same `moclo.in` domain. On 2026-10-13, all three subdomains resolved to `187.127.189.10`. The user verified HTTPS 200 for the portal, dashboard, authorization-server metadata, and both MCP protected-resource metadata paths. Unauthenticated GET requests to both MCP endpoints returned 401 with a `WWW-Authenticate` challenge pointing to the correct resource metadata URL. Earlier VPS details: Ubuntu 24.04.4, Nginx owns ports 80/443, 3.2 GiB available memory, no swap, and 44 GiB available disk. Docker Compose reports `app`, `db`, `scheduler`, `smsgw`, `mcp-citizen`, and `mcp-officer` running; host proxy ports 18000-18002 are loopback-only. Authenticated MCP client flows, application/decision visibility, and restart persistence still require verification. Never paste SSH passwords, OAuth tokens, applicant data, or private keys into chat.
