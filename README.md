# Surge — Smart Time & Leave Assistant

Modular monolithic web platform built for **Surge Global** with **React + TypeScript + Tailwind CSS v4**, **FastAPI + SQLAlchemy 2.x**, and **Hosted PostgreSQL** (Neon / Supabase / RDS).

## Architecture: Modular Monolith

```text
backend/app/
├── core/                 # Shared kernel: config, database engine, security/JWT, event bus
├── demo/                 # Backup replay of signed demo webhook deliveries (US32)
└── modules/
    ├── identity/         # 7-unit Surge org hierarchy, auth, JWT refresh rotation, HR->IT onboarding/termination, privacy settings, audit logs
    ├── projects/         # Projects, members, tool resources, PM->IT access requests, external identities (tool accounts)
    ├── integrations/     # Signed GitHub & Jira webhooks, .ics calendar import, evidence and its project matching
    ├── timesheets/       # Suggested hours, weekly timesheet with manual lines, submit, two-tier approvals
    └── notifications/    # In-app notifications (bell) for access and timesheet events
```

Each module keeps `models.py`, `repository.py`, `service.py`, `schemas.py`, `contracts.py` and `router.py`; modules reach each other only through `contracts.py`. Role checks live in the services and write an `rbac.denied` audit row.

**Sprint 2 (not built yet):** live Google Calendar connector, HR payroll CSV export, `leave/` (policies, balances, unified manager approval), `analytics/` (Leadership BI), estimated vs actual project hours.

## Sprint 1 Features
| Story | Screen | Endpoints |
|-------|--------|-----------|
| US01 Sign in | Login | `/api/auth/login`, `/api/auth/demo-login`, `/api/auth/refresh`, `/api/auth/me` |
| US02 Employee accounts | User Portal / Department Roster | `/api/users`, `/api/account-requests` (HR requests, IT reviews) |
| US21 Projects | Projects / Project Approvals | `/api/projects`, `/api/projects/{id}/review`, `/api/projects/{id}/members` |
| US29 Tool resources | Projects | `/api/projects/{id}/resources` |
| US30 Resource access | Projects, Access requests | `/api/projects/{id}/access-requests`, `/api/access-requests/{id}/review` |
| US15 Suggestion sources and privacy | Account & Security | `PUT /api/auth/me/privacy` |
| US16 Calendar activity | My timesheet (Import calendar .ics) | `POST /api/integrations/calendar/import` |
| US17 GitHub and Jira activity | My timesheet (evidence) | `POST /api/integrations/github`, `POST /api/integrations/jira`, `/api/integrations/evidence` |
| US32 Demo world and backup replay | — | seed data; `python -m app.demo.replay` (see below) |
| US18 Weekly timesheet from suggestions | My timesheet | `GET /api/timesheets/me` |
| US08 Manual lines | My timesheet | `POST /api/timesheets/{id}/lines`, `PATCH /api/timesheets/lines/{id}` |
| US09 Submit | My timesheet | `POST /api/timesheets/{id}/submit` |
| US10 Two-tier approvals | Approvals | `/api/timesheets/approvals`, `.../{id}/approve`, `.../{id}/return` |
| US11 Notifications | Bell in the header | `/api/notifications`, `/api/notifications/{id}/read` |
| US23 Change history (foundation) | Security Audit | `/api/security/audit-logs` |

## Surge Organizational Model
- **4 Client-Facing Sectors**: `Design`, `Marketing`, `Technology`, `Robotics` (each has 1 Department Manager, standalone `project_manager` roles, and `employee`s).
- **3 Internal Departments**: `HR`, `IT` (each has 1 Department Manager + Employees), and `Leadership` (executive level — no separate manager or standard employees).
- **Project Manager (`project_manager`)**: Standalone role within the 4 client sectors, provisioned via HR → IT onboarding and reporting directly to their Sector Manager.
- **Employment Types (Contracted Capacity Baseline)**: `full_time` (40h/wk), `part_time` (20h/wk), `intern` (30h/wk, fixed-term), `consultant` (40h/wk, fixed-term).

## Quick Start

### 1. Backend (`http://localhost:8000`, Swagger UI at `/docs`)
```powershell
cd backend
python -m venv .venv
# requirements-dev.txt = runtime requirements.txt + pytest; production images install only requirements.txt
.\.venv\Scripts\pip.exe install -r requirements-dev.txt
copy .env.example .env
# Edit backend/.env with your hosted PostgreSQL DATABASE_URL and JWT_SECRET_KEY
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

### 2. Frontend (`http://localhost:5173`)
```powershell
cd frontend
npm install
npm run dev
```

### 3. Run Tests & Build
```powershell
# Backend test suite; the summary line shows the current pass count
cd backend
.\.venv\Scripts\python.exe -m pytest -q

# Frontend TypeScript & Vite production build
cd ..\frontend
npm run build
```

## Environment Variables
Set in `backend/.env` (copy `backend/.env.example`). Never commit real values; `.env` stays untracked.

| Variable | Default | Purpose |
|----------|---------|---------|
| `APP_NAME` | `Surge Smart Time & Leave Assistant` | API title |
| `ENVIRONMENT` | `development` | `development`, `staging` or `production`; reported by `/api/health`. `production` refuses to start with default or short (< 32 characters) secrets, demo login on, `COOKIE_SECURE=false`, a SQLite `DATABASE_URL`, or `SEED_DEMO_DATA=true` with the default `DEMO_SEED_PASSWORD` |
| `DATABASE_URL` | `sqlite:///./surge_time_leave_dev.db` | Hosted PostgreSQL URL; SQLite only for local smoke tests |
| `JWT_SECRET_KEY` | dev placeholder | Signs access tokens; long random value outside development |
| `JWT_ALGORITHM` | `HS256` | JWT signing algorithm |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Access token lifetime |
| `REFRESH_TOKEN_EXPIRE_DAYS` | `7` | Refresh token lifetime |
| `TOKEN_ENCRYPTION_KEY` | dev placeholder | Reserved for stored integration tokens (none are stored yet); still required in production, separate from `JWT_SECRET_KEY` |
| `MAX_FAILED_LOGIN_ATTEMPTS` | `5` | Failed logins before lockout |
| `ACCOUNT_LOCKOUT_MINUTES` | `15` | Lockout length |
| `ENABLE_DEMO_LOGIN` | `true` | One-click demo accounts; must be `false` in production |
| `SEED_DEMO_DATA` | `true` | Seed the org and the demo world at startup |
| `DEMO_SEED_PASSWORD` | `SurgeGlobal2026!` | Password given to seeded accounts when they are first created (existing accounts keep theirs); use a private value on any public host |
| `COOKIE_SECURE` | `false` | `true` behind HTTPS |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Comma-separated allowed frontend origins |
| `GITHUB_WEBHOOK_SECRET` | empty | Secret of the GitHub org webhook; mis-signed deliveries get 401, an empty secret makes the endpoint return 503 |
| `JIRA_WEBHOOK_SECRET` | empty | Secret of the Jira webhook; same rules as GitHub |
| `DEMO_REPLAY_BASE_URL` | `http://localhost:8000` | Backend the demo replay posts to |
| `APP_BASE_URL` | `http://localhost:5173` | Public origin of the app; "Connect GitHub / Jira" builds its OAuth callback URLs and post-connect redirects from it |
| `GITHUB_OAUTH_CLIENT_ID`, `GITHUB_OAUTH_CLIENT_SECRET` | empty | GitHub OAuth App used by "Connect GitHub"; the button is offered (and `POST /api/integrations/github/connect` answers instead of 503) only when both are set |
| `ATLASSIAN_OAUTH_CLIENT_ID`, `ATLASSIAN_OAUTH_CLIENT_SECRET` | empty | Atlassian developer-console app (User Identity API, `read:me`) used by "Connect Jira"; same rule |
| `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET` | empty | Google Cloud web client (Calendar API; scopes `calendar.events.owned.readonly` to read and `calendar.events.owned`, asked for only when someone switches on "approved leave in my calendar") used by "Connect Google Calendar"; redirect address `{APP_BASE_URL}/api/integrations/google/connect/callback`; same rule |
| `WEBHOOK_HOSTS` | empty | Comma-separated hostnames (for example `hooks.nutechsolutions.online`) that answer only `POST /api/integrations/github` and `/jira`; everything else on them is 404. Empty means no gate |
| `FRONTEND_DIST_DIR` | empty | Folder of the built React app for FastAPI to serve (`/assets`, and `index.html` for any non-`/api` path). Set to `/app/frontend_dist` by the root `Dockerfile`; leave empty locally |

## Demo Accounts (Password: `SurgeGlobal2026!` locally, or your `DEMO_SEED_PASSWORD`; one-click login requires `ENABLE_DEMO_LOGIN=true`)
- **IT Manager**: `it.manager@surge.global` (Security ops, user provisioning, unlocks, password resets, Audit Logs)
- **HR Manager**: `hr.manager@surge.global` (People lifecycle, onboarding/offboarding, employment contracts, Audit Logs)
- **Technology Manager**: `tech.manager@surge.global` (Department roster & sector oversight)
- **Design Manager**: `design.manager@surge.global` (Department roster & sector isolation)
- **Technology Project Manager**: `alex.rivera@surge.global` (Standalone `project_manager` role reporting to Technology Manager)
- **Technology Employee (Intern)**: `maya.fernando@surge.global` (30h/wk contracted intern)
- **Design Employee (Part-Time)**: `liam.perera@surge.global` (20h/wk contracted part-time)
- **Robotics Employee (Consultant)**: `devon.silva@surge.global` (40h/wk fixed-term consultant)
- **Leadership**: `elena.vance@surge.global` (Executive read-only org & audit overview)

## Demo World and Backup Replay (US32)
- The seed creates the fictional projects **TECH-NOVA** (renamed from `TECH-ATLAS`; Jira `NOVA`, repo `Surge-Global-PPPM/Nova`), **TECH-ORBIT**, **DES-LUMEN** and **ROB-ROVER** with their members, resources and placeholder tool accounts (`DEMO_TOOL_ACCOUNTS` in `backend/app/seed.py`). There are no migrations: after pulling new tables, columns or seed data (for example, a local database that still holds `TECH-ATLAS`, or one without the Jira `role` column on `integrations_activity_logs`), **reset the database** (delete `backend/surge_time_leave_dev.db`, or see [docs/deployment.md](docs/deployment.md) section 8).
- Backup replay (needs `GITHUB_WEBHOOK_SECRET` and `JIRA_WEBHOOK_SECRET` set to the server's values): `cd backend && .venv/bin/python -m app.demo.replay [--week-start YYYY-MM-DD] [--base-url URL]`. Running it twice for the same week adds nothing. After upgrading to the version with the live calendar, do not replay a week that was already replayed before the upgrade: its demo meetings would be added a second time.

## Deployment
Run the whole stack (PostgreSQL, backend, frontend on `http://localhost:8080`) with `docker compose up -d --build`. For hosting under the team domain with HTTPS, environment variables, the GitHub and Jira webhooks, the database reset and the demo replay fallback, follow [docs/deployment.md](docs/deployment.md).

Hosted: the root `Dockerfile` builds one image that serves the React app and `/api`. The live site runs it on AWS EC2; see [deploy/aws/README.md](deploy/aws/README.md). With `ENVIRONMENT=production` the app redirects `http` to `https` (from `X-Forwarded-Proto`) and sends HSTS.
