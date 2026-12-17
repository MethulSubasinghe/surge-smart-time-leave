# Surge — Smart Time & Leave Assistant

Modular monolithic web platform built for **Surge Global** with **React + TypeScript + Tailwind CSS v4**, **FastAPI + SQLAlchemy 2.x**, and **Hosted PostgreSQL** (Neon / Supabase / RDS).

## Architecture: Modular Monolith

```text
backend/app/
├── core/                 # Shared kernel: config, PostgreSQL engine, security/JWT/RBAC, event bus
└── modules/
    ├── identity/         # Part 1: 7-unit Surge org hierarchy, auth, JWT refresh rotation, RBAC, HR->IT onboarding/termination, PM elevations, audit logs
    ├── integrations/     # Part 2: Live Google Calendar, GitHub & Jira worktool log connectors
    ├── timesheets/       # Part 2: Pre-filled timesheets, validation loop, two-tier approvals & HR payroll CSV export
    └── (Sprint 2)        # leave/ (HR policies, balances, dropdown, unified manager approval), analytics/ (Leadership BI), projects/ (estimated vs actual)
```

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
.\.venv\Scripts\pip.exe install -r requirements.txt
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
# Backend security, hierarchy & RBAC test suite
cd backend
.\.venv\Scripts\python.exe -m pytest -v

# Frontend TypeScript & Vite production build
cd ..\frontend
npm run build
```

## Demo Accounts (Password: `SurgeGlobal2026!`, requires `ENABLE_DEMO_LOGIN=true`)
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
- The seed creates the fictional projects **TECH-NOVA** (renamed from `TECH-ATLAS`; Jira `NOVA`, repo `Surge-Global-PPPM/Nova`), **TECH-ORBIT**, **DES-LUMEN** and **ROB-ROVER** with their members, resources and placeholder tool accounts (`DEMO_TOOL_ACCOUNTS` in `backend/app/seed.py`). An existing local database still holds `TECH-ATLAS`: **reset it** (delete `backend/surge_time_leave_dev.db`, or see [docs/deployment.md](docs/deployment.md) section 8).
- Backup replay (needs `GITHUB_WEBHOOK_SECRET` and `JIRA_WEBHOOK_SECRET` set to the server's values): `cd backend && .venv/bin/python -m app.demo.replay [--week-start YYYY-MM-DD] [--base-url URL]`. Running it twice for the same week adds nothing.

## Deployment
Run the whole stack (PostgreSQL, backend, frontend on `http://localhost:8080`) with `docker compose up -d --build`. For hosting under the team domain with HTTPS, environment variables, the GitHub and Jira webhooks, the database reset and the demo replay fallback, follow [docs/deployment.md](docs/deployment.md).
