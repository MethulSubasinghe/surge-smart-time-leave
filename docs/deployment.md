# Deployment Runbook (Sprint 1, Phase 9)

How to put Smart Time & Leave online under the team domain and connect the live GitHub and Jira webhooks.

Replace every `<placeholder>` with the real value. Never paste a real secret into this file, a ticket, chat or the repository.

Two ways to run it:

- **Heroku (the hosted Sprint 1 app):** the section below. One container serves the React app and `/api`.
- **Docker Compose (local, or a self-managed server):** sections 1 to 9 further down.

## Heroku: `app.nutechsolutions.online` and `hooks.nutechsolutions.online`

Basic dyno (always on; Eco sleeps after 30 minutes, too slow for webhooks) plus Heroku Postgres Essential-0. Each step that changes something outside this laptop needs the team's approval first.

### How the pieces fit

```text
Browser ──https──> app.nutechsolutions.online ──┐
GitHub / Jira ─https─> hooks.nutechsolutions.online ─┤ Heroku router (TLS, ACM) ──> one web dyno: uvicorn on $PORT
                                                │     FastAPI: /api/*  +  React build (/assets, index.html)
                                                └──> Heroku Postgres (DATABASE_URL)
```

- Files: root `Dockerfile` (builds the frontend, then the Python image without pytest), `heroku.yml` (`build: docker: web: Dockerfile`), root `.dockerignore`. Compose files are not used on Heroku.
- `FRONTEND_DIST_DIR=/app/frontend_dist` and `FORWARDED_ALLOW_IPS=*` are baked into the image; do not set them as config vars.
- Hosts listed in `WEBHOOK_HOSTS` answer only `POST /api/integrations/github` and `POST /api/integrations/jira`; anything else on them (`/`, `/docs`, `/api/auth/login`) is a 404.
- With `ENVIRONMENT=production` the app answers `X-Forwarded-Proto: http` with a 308 to `https://`, and sends HSTS. Heroku's router (over)writes that header and leaves redirects to the app.
- The default `<app>.herokuapp.com` name also reaches the dyno and is **not** gated. It behaves like `app.…`.

### Database SSL

Heroku Postgres "requires SSL connections", and its `DATABASE_URL` (`postgres://…`) carries no `sslmode`. `backend/app/core/database.py` therefore encrypts a remote connection whose URL has **no** `sslmode` without checking the server certificate: Heroku's URL cannot carry a CA bundle and is overwritten on failover. Any explicit `sslmode=require` or `verify-full` (Neon, Supabase, RDS) keeps full certificate checking, and local hosts (`localhost`, `127.0.0.1`, `::1`, the Compose `db` service) use no SSL. To check Heroku's certificate too, connect with `?sslmode=verify-full` and make the provider's CA bundle available to the image, if the provider publishes one.

### H1. Create the app **[Deployer]**

Requires the Heroku Student Pack offer claimed and `heroku login` done on this laptop. Run from the repository root:

```bash
heroku apps:create <app-name> --stack container   # also adds the "heroku" git remote
# app already exists?  heroku git:remote -a <app-name>  &&  heroku stack:set container -a <app-name>
heroku addons:create heroku-postgresql:essential-0 -a <app-name>   # sets DATABASE_URL
```

### H2. Config vars **[Deployer]**

Generate each secret separately with `openssl rand -hex 32`. Type the values into the command, never into a file in the repository.

```bash
heroku config:set -a <app-name> \
  ENVIRONMENT=production \
  JWT_SECRET_KEY=<openssl rand -hex 32> \
  TOKEN_ENCRYPTION_KEY=<openssl rand -hex 32> \
  GITHUB_WEBHOOK_SECRET=<openssl rand -hex 32> \
  JIRA_WEBHOOK_SECRET=<openssl rand -hex 32> \
  ENABLE_DEMO_LOGIN=false \
  COOKIE_SECURE=true \
  CORS_ORIGINS=https://app.nutechsolutions.online \
  WEBHOOK_HOSTS=hooks.nutechsolutions.online \
  SEED_DEMO_DATA=true \
  DEMO_SEED_PASSWORD='<private password, shared with the team privately>' \
  DEMO_REPLAY_BASE_URL=https://hooks.nutechsolutions.online
```

`DATABASE_URL` comes from the add-on; the code rewrites `postgres://` for pg8000. The backend refuses to start in production with default or short secrets, demo login on, `COOKIE_SECURE=false`, SQLite, or the README's demo password.

### H3. Deploy **[Deployer]**

```bash
git push heroku sprint-1-plan:main         # Heroku builds the root Dockerfile through heroku.yml
heroku ps:type web=basic -a <app-name>     # always-on Basic dyno, not Eco; needs the web process from the first push
heroku logs --tail -a <app-name>           # watch start-up; tables and the seed are created on first start
```

Check `https://<app-name>.herokuapp.com/api/health` returns `"environment": "production"`.

### H4. Domains and TLS **[Deployer, then Domain owner]**

```bash
heroku domains:add app.nutechsolutions.online -a <app-name>
heroku domains:add hooks.nutechsolutions.online -a <app-name>
heroku domains -a <app-name>               # prints the DNS Target for each name
```

In Cloudflare (DNS for `nutechsolutions.online`), add two `CNAME` records with the **proxy status set to DNS only (grey cloud)**, because Heroku "recommends against using ACM with Cloudflare":

| Type | Name | Target | Proxy status |
|---|---|---|---|
| CNAME | `app` | `<DNS Target for app.… from heroku domains>` | DNS only |
| CNAME | `hooks` | `<DNS Target for hooks.… from heroku domains>` | DNS only |

No `AAAA` records (ACM does not support them). If the zone has a `CAA` record, it must allow `letsencrypt.org`. Then:

```bash
heroku certs:auto:enable -a <app-name>
heroku certs:auto --wait -a <app-name>     # until both names show a certificate
```

### H5. Webhooks **[Org owner / Jira admin: Methul]**

As sections 5 and 6 below, with these URLs:

- GitHub: `https://hooks.nutechsolutions.online/api/integrations/github`. Re-enable the three repository webhooks with this URL and send the secret again on every update. Add Nova (admin on the repo, or an org webhook).
- Jira: `https://hooks.nutechsolutions.online/api/integrations/jira`.

The secrets are the `GITHUB_WEBHOOK_SECRET` and `JIRA_WEBHOOK_SECRET` config vars (`heroku config:get GITHUB_WEBHOOK_SECRET -a <app-name>`), passed only through a private channel.

**Connect GitHub / Jira.** Employees link their own tool accounts, so IT never types a login or account ID. Register a GitHub OAuth App (under the org, no scopes) and an Atlassian developer-console app with the User Identity API and the `read:me` scope. Their callback URLs are `{APP_BASE_URL}/api/integrations/github/connect/callback` and `{APP_BASE_URL}/api/integrations/jira/connect/callback` (here `https://app.nutechsolutions.online/...`). Set `APP_BASE_URL` and the four `GITHUB_OAUTH_CLIENT_ID` / `_SECRET` and `ATLASSIAN_OAUTH_CLIENT_ID` / `_SECRET` config vars, passed only through a private channel. A tool whose id or secret is empty is simply not offered.

### H6. Check from outside

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://hooks.nutechsolutions.online/                   # 404
curl -s -o /dev/null -w '%{http_code}\n' https://hooks.nutechsolutions.online/docs               # 404
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://hooks.nutechsolutions.online/api/auth/login   # 404
curl -s -o /dev/null -w '%{http_code}\n' -X POST https://hooks.nutechsolutions.online/api/integrations/github  # 401 (unsigned)
curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' http://app.nutechsolutions.online/timesheet  # 308 https://…
```

Then sign in on `https://app.nutechsolutions.online`. The GitHub ping must show 200 in Recent Deliveries.

### H7. Demo replay fallback

```bash
heroku run -a <app-name> python -m app.demo.replay --base-url https://hooks.nutechsolutions.online
```

Optional `--week-start YYYY-MM-DD` (a Saturday). Running it twice adds nothing.

### Reset the Heroku database

Tables are created at start-up (no migrations). After pulling new columns or seed projects: `heroku pg:reset DATABASE_URL -a <app-name> --confirm <app-name>`, then `heroku restart -a <app-name>`. This **deletes all data**.

## Docker Compose (local or self-managed server)

## Who does what

| Tag | Person | Needed for |
|---|---|---|
| **[Domain owner]** | Whoever controls the team domain's DNS (still to be agreed) | DNS records |
| **[Deployer]** | Whoever runs the server | Server, secrets, HTTPS, rehearsal |
| **[Org owner: Methul]** | Owner of the `Surge-Global-PPPM` GitHub organisation | GitHub org webhook |
| **[Jira admin: Methul]** | Site admin of the demo Jira site | Jira webhook |

## How the pieces fit

```text
Browser ──https──> app.<team-domain> ─┐
GitHub / Jira ─https─> api.<team-domain> ─┤ Caddy (HTTPS) ──> nginx :8080 ──/api/──> backend :8000 ──> PostgreSQL
                                          └──────────────── /  (React build)
```

- The frontend calls relative `/api/...` URLs. So the browser talks only to `app.<team-domain>`, and nginx inside the frontend container forwards `/api/` to the backend. **If that `/api/` forwarding is missing, login breaks.**
- `api.<team-domain>` exists for the GitHub and Jira webhooks. It goes through the same nginx, so the backend port 8000 is never published.
- Files: `docker-compose.yml` (repo root), `backend/Dockerfile`, `frontend/Dockerfile`, `frontend/nginx.conf`.

## 1. Prepare the server **[Deployer]**

1. Get a Linux server with a public IP address `<server-ip>`.
2. Install Docker with the Compose plugin, and Caddy (https://caddyserver.com/docs/install).
3. Open ports **80** and **443** to the internet. Keep 8080 closed to the internet (Caddy reaches it locally).
4. Clone the repository and check out the branch to deploy.

## 2. DNS **[Domain owner]**

1. Create two `A` records pointing to `<server-ip>`:
   - `api.<team-domain>`
   - `app.<team-domain>`
2. Remove any stale `AAAA` record for those names that does not reach the server.
3. Wait until `dig +short app.<team-domain>` and `dig +short api.<team-domain>` both print `<server-ip>`. Do this **before** step 4, or Caddy cannot get certificates.

## 3. Environment variables and secrets **[Deployer]**

1. Copy the example file: `cp backend/.env.example backend/.env` (`.env` is git-ignored).
2. Generate each secret separately, one per variable:

   ```bash
   openssl rand -hex 32
   ```

3. Set these in `backend/.env`:

| Variable | Value | Notes |
|---|---|---|
| `DATABASE_URL` | See below | Hosted or local PostgreSQL |
| `JWT_SECRET_KEY` | `<openssl rand -hex 32>` | Signs login tokens |
| `TOKEN_ENCRYPTION_KEY` | `<openssl rand -hex 32>` | Different from `JWT_SECRET_KEY` |
| `GITHUB_WEBHOOK_SECRET` | `<openssl rand -hex 32>` | Give the same value to Methul for step 5, privately |
| `JIRA_WEBHOOK_SECRET` | `<openssl rand -hex 32>` | Give the same value to Methul for step 6, privately |
| `CORS_ORIGINS` | `https://app.<team-domain>` | Comma-separated if more than one |
| `APP_BASE_URL` | `https://app.<team-domain>` | Origin used for the "Connect GitHub / Jira" OAuth callbacks (see H5) |
| `GITHUB_OAUTH_CLIENT_ID` / `_SECRET`, `ATLASSIAN_OAUTH_CLIENT_ID` / `_SECRET` | From the two OAuth apps (see H5) | Private; a tool with an empty id or secret is not offered |
| `COOKIE_SECURE` | `true` | Refresh cookie only over HTTPS |
| `ENABLE_DEMO_LOGIN` | `false` | One-click login without a password; the backend refuses to start with `true` when `ENVIRONMENT=production` |
| `SEED_DEMO_DATA` | `true` for the demo, `false` afterwards | Seeds the fictional Surge organisation at start-up |
| `DEMO_SEED_PASSWORD` | `<a private password>` | Password of the seeded accounts. Their emails are public in the README, so on a public host they **must** use a private password, shared with the team privately. The backend refuses to start with the default while `SEED_DEMO_DATA=true`. Set it before the first start: accounts that already exist keep their password |
| `ENVIRONMENT` | `production` | Shown on `/api/health`; the backend refuses to start if `JWT_SECRET_KEY` or `TOKEN_ENCRYPTION_KEY` is a development default or shorter than 32 characters, `COOKIE_SECURE` is `false`, or `DATABASE_URL` is SQLite |

4. **Database choice.** `docker-compose.yml` sets `DATABASE_URL` itself, so the value in `backend/.env` is ignored under Compose:
   - **Local PostgreSQL container (default):** do nothing. The backend uses the `db` service and its `pgdata` volume.
   - **Hosted PostgreSQL (Neon, Supabase, RDS):** put `DATABASE_URL=postgresql://<user>:<password>@<host>/<db>?sslmode=require` in a file named `.env` at the **repository root** (git-ignored; Compose reads it), or export it in the shell before `docker compose up`. The `db` container still starts but stays unused.
5. `FORWARDED_ALLOW_IPS` is set to `*` in `docker-compose.yml`. That is safe only while the backend port stays unpublished. If you ever publish port 8000, change it to the proxy's IP or network (for example `172.18.0.0/16`).
6. **Audit IPs.** The audit log records the right-most `X-Forwarded-For` hop, the one the nearest proxy appended. With the Compose chain (Caddy, then nginx) that hop is Caddy as nginx sees it, so audit rows and the session list show a container or Docker gateway address (for example `172.18.0.1`), not the visitor's. On Heroku the router appends the real client IP as the right-most hop, so the real address is recorded there.

## 4. Start the app and HTTPS **[Deployer]**

1. Build and start: `docker compose up -d --build`
2. Check the app answers locally: `curl -s http://127.0.0.1:8080/api/health`
3. Put this in `/etc/caddy/Caddyfile` (both names go to nginx on port 8080):

   ```caddy
   app.<team-domain> {
       reverse_proxy 127.0.0.1:8080
   }

   api.<team-domain> {
       reverse_proxy 127.0.0.1:8080
   }
   ```

4. Reload Caddy: `sudo systemctl reload caddy`. Caddy gets the HTTPS certificates automatically.
5. Check from your own machine:
   - `curl -s https://api.<team-domain>/api/health` returns JSON.
   - `https://app.<team-domain>` shows the login page, and a demo account can sign in with its password.

If the host already terminates TLS (a platform load balancer, for example), skip Caddy and point both names at port 8080 through that load balancer instead.

## 5. GitHub organisation webhook **[Org owner: Methul]**

Webhook URL: `https://api.<team-domain>/api/integrations/github`

**Option A: command line** (needs the `admin:org_hook` scope: `gh auth refresh -h github.com -s admin:org_hook`).

1. Save this as `hook.json` outside the repository, with the real secret from step 3:

   ```json
   {
     "name": "web",
     "active": true,
     "events": ["push", "pull_request", "pull_request_review"],
     "config": {
       "url": "https://api.<team-domain>/api/integrations/github",
       "content_type": "json",
       "secret": "<GITHUB_WEBHOOK_SECRET>",
       "insecure_ssl": "0"
     }
   }
   ```

2. Create the hook, then delete `hook.json`:

   ```bash
   gh api --method POST /orgs/Surge-Global-PPPM/hooks --input hook.json
   ```

3. Note the `id` in the reply as `<hook-id>`.

**Option B: web interface.** Organisation **Settings → Webhooks → Add webhook**:

- Payload URL: `https://api.<team-domain>/api/integrations/github`
- Content type: `application/json`
- Secret: the `GITHUB_WEBHOOK_SECRET` value
- SSL verification: enabled
- Events: "Let me select individual events" → **Pushes**, **Pull requests**, **Pull request reviews**
- Active: ticked

**Check the ping.** GitHub sends a `ping` when the hook is created. Open the hook's **Recent Deliveries** tab: the `ping` must show a green tick (2xx response). To send another: `gh api --method POST /orgs/Surge-Global-PPPM/hooks/<hook-id>/pings`. A red mark usually means a wrong URL, a secret that does not match `backend/.env`, or DNS/HTTPS not ready.

## 6. Jira webhook **[Jira admin: Methul]**

Follow step 5 of `work/smart-time-leave/sprint-1/jira-setup-guide.md` ("Create the webhook"), with these values:

| Field | Value |
|---|---|
| Name | `Smart Time & Leave – demo` |
| Status | Enabled |
| URL | `https://api.<team-domain>/api/integrations/jira` (note the `/api` prefix; the guide's draft address lacks it) |
| Secret | The `JIRA_WEBHOOK_SECRET` value from step 3 |
| Events | Issue: **updated** (and **created**) |
| JQL filter | `project in (NOVA, ORB)` |

Save it. The secret travels only through a private channel and lives only in `backend/.env`.

## 7. Rehearsal **[Deployer, with Methul]**

1. **GitHub:** push a small commit to `orbit-app` as `thiva2k`. Within a minute the matching evidence appears in the app for the mapped persona.
2. **Jira:** move a NOVA issue to **In Progress**, then to **Done**. The event appears for the mapped persona each time.
3. **Idempotency:** in GitHub, open the push delivery under the hook's **Recent Deliveries** and click **Redeliver**. The redelivery succeeds (2xx), and the app still shows that commit **once**, not twice.
4. If something does not arrive: check the delivery's response code in GitHub or Jira, `docker compose logs backend --tail 100`, the URL (https, `/api/integrations/...`), and that the secret matches exactly.

## 8. Reset the database after pulling new tables or seed data **[Deployer]**

Tables are created at start-up (no migrations). New tables appear on their own, but **new columns on existing tables, or new seed projects, need a fresh database** (projects are only seeded when the table is empty).

- **Local container:** `docker compose down -v && docker compose up -d --build`. The `-v` deletes the `pgdata` volume, so **all data is lost**; the demo seed is recreated on start-up when `SEED_DEMO_DATA=true`.
- **Hosted PostgreSQL:** drop and recreate the database (or reset the branch) in the provider's console, then `docker compose restart backend`.

## 9. Fallback: demo replay **[Deployer]**

If the live webhooks fail on demo day, replay the recorded, signed demo deliveries through the real endpoints:

```bash
docker compose exec backend python -m app.demo.replay
```

Optional: `--week-start YYYY-MM-DD` (a Saturday) and `--base-url URL`. Running it twice adds nothing the second time. Inside the container the default `DEMO_REPLAY_BASE_URL=http://localhost:8000` is correct; leave it unset.

## After the demo

Set `SEED_DEMO_DATA=false` in `backend/.env` (`ENABLE_DEMO_LOGIN` is already `false` in production), then `docker compose up -d --force-recreate backend`. Ask Methul to disable or delete both webhooks if the server goes offline.
