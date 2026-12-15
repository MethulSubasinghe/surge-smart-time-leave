# Surge — Smart Time & Leave Assistant

Modular monolithic web platform built for **Surge Global** with **React + TypeScript + Tailwind CSS v4**, **FastAPI + SQLAlchemy 2.x**, and **Hosted PostgreSQL** (Neon / Supabase / RDS).

## Architecture: Modular Monolith

```text
backend/app/
├── core/                 # Shared kernel: config, PostgreSQL engine, security/JWT/RBAC, event bus
└── modules/
    ├── identity/         # Part 1: 7-unit Surge org hierarchy, auth, JWT refresh rotation, RBAC, PM elevations, audit logs
    ├── integrations/     # Part 2: Live Google Calendar, GitHub & Jira connectors
    ├── timesheets/       # Part 2: Prefilled timesheets, validation loop & HR payroll CSV export
    ├── capacity/         # Part 3: Strictly scoped employee capacity & time-sensitive task assignment
    ├── projects/         # Part 4: Estimated vs. actual effort & two-way Worktool sync
    └── (Sprint 2)        # leave/ (HR policies, balances, dropdown, unified manager approval) & analytics/ (Leadership BI)
```

## Surge Organizational Model
- **4 Client-Facing Sectors**: `Design`, `Marketing`, `Technology`, `Robotics` (each has 1 Department Manager + Employees).
- **3 Internal Departments**: `HR`, `IT` (each has 1 Department Manager + Employees), and `Leadership` (executive level — no separate manager or standard employees).
- **Project Manager Elevation**: Department Managers grant/revoke project-scoped PM elevation to employees *within their own department*; elevated PMs retain their reporting line to their Department Manager while receiving scoped project controls.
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
- **Technology Manager**: `tech.manager@surge.global` (Department roster + grant/revoke PM elevation for Technology employees)
- **Design Manager**: `design.manager@surge.global` (Department roster + grant/revoke PM elevation for Design employees)
- **Technology Employee (Elevated PM)**: `alex.rivera@surge.global` (Reports to Technology Manager, holds active PM elevation)
- **Technology Employee (Intern)**: `maya.fernando@surge.global` (30h/wk contracted intern)
- **Design Employee (Part-Time)**: `liam.perera@surge.global` (20h/wk contracted part-time)
- **Robotics Employee (Consultant)**: `devon.silva@surge.global` (40h/wk fixed-term consultant)
- **Leadership**: `elena.vance@surge.global` (Executive read-only org & audit overview)
