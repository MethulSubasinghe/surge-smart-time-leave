import logging
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.dates import business_today
from app.core.security import hash_password
from app.modules.identity.models import (
    AccountRequest,
    AccountRequestStatus,
    AccountRequestType,
    Department,
    DepartmentCode,
    DepartmentKind,
    EMPLOYMENT_CONTRACT_DEFAULTS,
    EmploymentType,
    User,
    UserPrivacySetting,
    UserRole,
)
from app.modules.identity.repository import identity_repo
from app.modules.leave.models import LeaveAdjustment, LeaveHoliday, LeavePolicy, LeaveType
from app.modules.leave.repository import leave_repo
from app.modules.projects.models import (
    ExternalIdentity,
    Project,
    ProjectMembership,
    ProjectResource,
    ProjectStatus,
)
from app.modules.projects.repository import normalize_handle, normalize_ref, project_repo

logger = logging.getLogger(__name__)

DEFAULT_DEMO_PASSWORD = Settings.model_fields["demo_seed_password"].default  # local/test default

SURGE_DEPARTMENTS = [
    (
        DepartmentCode.DESIGN,
        "Design",
        DepartmentKind.SECTOR,
        True,
        "Brand, product design, UX research, and design systems.",
    ),
    (
        DepartmentCode.MARKETING,
        "Marketing",
        DepartmentKind.SECTOR,
        True,
        "Growth marketing, performance campaigns, content, and digital strategy.",
    ),
    (
        DepartmentCode.TECHNOLOGY,
        "Technology",
        DepartmentKind.SECTOR,
        True,
        "Full-stack software engineering, cloud architecture, and AI platforms.",
    ),
    (
        DepartmentCode.ROBOTICS,
        "Robotics",
        DepartmentKind.SECTOR,
        True,
        "Autonomous systems, embedded engineering, and hardware R&D.",
    ),
    (
        DepartmentCode.HR,
        "HR",
        DepartmentKind.INTERNAL,
        True,
        "People operations, employment contracts, payroll exports, and leave policy.",
    ),
    (
        DepartmentCode.IT,
        "IT",
        DepartmentKind.INTERNAL,
        True,
        "Information security, account lifecycle, access control, and infrastructure.",
    ),
    (
        DepartmentCode.LEADERSHIP,
        "Leadership",
        DepartmentKind.INTERNAL,
        False,
        "Executive leadership team (no department manager or standard employees).",
    ),
]


# Proposed starting values for a 40h week, not legal advice: HR must confirm them.
# (code, name, paid, hours a year, hours per request)
_LEAVE_DEFAULTS = [
    ("annual", "Annual leave", True, Decimal(112), None),  # 14 days
    ("sick", "Sick leave", True, Decimal(56), None),  # 7 days
    ("bereavement", "Bereavement leave", True, None, Decimal(24)),  # 3 days per event
    ("unpaid", "Unpaid leave", False, None, None),
]


def seed_leave_defaults(db: Session, today: date) -> None:
    """Runs at every startup, production included. Adds only what is missing, so HR's changes stay."""
    for code, name, is_paid, yearly, per_request in _LEAVE_DEFAULTS:
        leave_type = leave_repo.get_type_by_code(db, code)
        if leave_type is None:
            leave_type = LeaveType(
                code=code, name=name, is_paid=is_paid, balance_limited=yearly is not None, request_limit_hours=per_request
            )
            db.add(leave_type)
            db.flush()
        if yearly is not None and not leave_repo.list_policies(db, type_id=leave_type.id):
            db.add(LeavePolicy(type_id=leave_type.id, hours_per_year=yearly, effective_from=date(today.year, 1, 1)))
    db.commit()


def seed_surge_organization(db: Session) -> None:
    """Idempotently seeds Surge's 7 organizational units, managers, employees, and sample PM elevation."""
    dept_map: dict[str, Department] = {}
    for code, name, kind, has_manager, description in SURGE_DEPARTMENTS:
        dept = identity_repo.get_department_by_code(db, code.value)
        if dept is None:
            dept = Department(
                code=code.value,
                name=name,
                kind=kind.value,
                has_manager=has_manager,
                description=description,
            )
            db.add(dept)
            db.flush()
        dept_map[code.value] = dept

    demo_pw_hash = hash_password(get_settings().demo_seed_password)

    def ensure_user(
        *,
        email: str,
        full_name: str,
        role: UserRole,
        dept_code: DepartmentCode,
        job_title: str,
        employment_type: EmploymentType = EmploymentType.FULL_TIME,
        weekly_hours: float | None = None,
        contract_start: date | None = None,
        contract_end: date | None = None,
        manager: User | None = None,
    ) -> User:
        existing = identity_repo.get_user_by_email(db, email)
        if existing is not None:
            return existing
        defaults = EMPLOYMENT_CONTRACT_DEFAULTS[employment_type]
        user = User(
            email=email.lower(),
            full_name=full_name,
            password_hash=demo_pw_hash,
            role=role.value,
            department_id=dept_map[dept_code.value].id,
            job_title=job_title,
            employment_type=employment_type.value,
            weekly_capacity_hours=weekly_hours if weekly_hours is not None else float(defaults["weekly_capacity_hours"]),
            paid_leave_eligible=bool(defaults["paid_leave_eligible"]),
            contract_start_date=contract_start,
            contract_end_date=contract_end,
            manager_id=manager.id if manager else None,
            is_active=True,
        )
        db.add(user)
        db.flush()
        db.add(UserPrivacySetting(user_id=user.id))
        return user

    # 1. Leadership (executive only — no department manager, no standard employees)
    leadership_user = ensure_user(
        email="elena.vance@surge.global",
        full_name="Elena Vance",
        role=UserRole.LEADERSHIP,
        dept_code=DepartmentCode.LEADERSHIP,
        job_title="Chief Executive Officer",
        contract_start=date(2022, 1, 10),
    )

    # 2. Internal Department Managers (IT & HR)
    it_manager = ensure_user(
        email="it.manager@surge.global",
        full_name="Marcus Patel",
        role=UserRole.MANAGER,
        dept_code=DepartmentCode.IT,
        job_title="Head of IT & Security",
        contract_start=date(2023, 3, 1),
    )
    hr_manager = ensure_user(
        email="hr.manager@surge.global",
        full_name="Nadia Perera",
        role=UserRole.MANAGER,
        dept_code=DepartmentCode.HR,
        job_title="People Operations Manager",
        contract_start=date(2023, 2, 15),
    )

    # Internal Staff
    ensure_user(
        email="kevin.rodrigo@surge.global",
        full_name="Kevin Rodrigo",
        role=UserRole.EMPLOYEE,
        dept_code=DepartmentCode.IT,
        job_title="Security Systems Engineer",
        contract_start=date(2024, 5, 1),
        manager=it_manager,
    )
    ensure_user(
        email="amara.sen@surge.global",
        full_name="Amara Sen",
        role=UserRole.EMPLOYEE,
        dept_code=DepartmentCode.HR,
        job_title="Payroll & People Specialist",
        contract_start=date(2024, 4, 1),
        manager=hr_manager,
    )

    # 3. Sector Managers (Design, Marketing, Technology, Robotics)
    design_manager = ensure_user(
        email="design.manager@surge.global",
        full_name="Claire Wijesinghe",
        role=UserRole.MANAGER,
        dept_code=DepartmentCode.DESIGN,
        job_title="Design Director",
        contract_start=date(2023, 1, 15),
    )
    marketing_manager = ensure_user(
        email="marketing.manager@surge.global",
        full_name="Kavya Silva",
        role=UserRole.MANAGER,
        dept_code=DepartmentCode.MARKETING,
        job_title="Marketing Manager",
        contract_start=date(2023, 6, 1),
    )
    tech_manager = ensure_user(
        email="tech.manager@surge.global",
        full_name="Sarah Chen",
        role=UserRole.MANAGER,
        dept_code=DepartmentCode.TECHNOLOGY,
        job_title="Engineering Manager",
        contract_start=date(2022, 9, 1),
    )
    robotics_manager = ensure_user(
        email="robotics.manager@surge.global",
        full_name="Dineth Jayawardena",
        role=UserRole.MANAGER,
        dept_code=DepartmentCode.ROBOTICS,
        job_title="Robotics Lead Manager",
        contract_start=date(2023, 8, 1),
    )

    # 4. Sector Project Managers & Employees across all 4 employment types
    alex_pm = ensure_user(
        email="alex.rivera@surge.global",
        full_name="Alex Rivera",
        role=UserRole.PROJECT_MANAGER,
        dept_code=DepartmentCode.TECHNOLOGY,
        job_title="Technical Project Manager",
        employment_type=EmploymentType.FULL_TIME,
        contract_start=date(2024, 1, 8),
        manager=tech_manager,
    )
    ensure_user(
        email="maya.fernando@surge.global",
        full_name="Maya Fernando",
        role=UserRole.EMPLOYEE,
        dept_code=DepartmentCode.TECHNOLOGY,
        job_title="Software Engineering Intern",
        employment_type=EmploymentType.INTERN,
        contract_start=date(2026, 9, 1),
        contract_end=date(2027, 3, 1),
        manager=tech_manager,
    )
    ensure_user(
        email="daniel.okafor@surge.global",
        full_name="Daniel Okafor",
        role=UserRole.EMPLOYEE,
        dept_code=DepartmentCode.TECHNOLOGY,
        job_title="Backend Engineer",
        employment_type=EmploymentType.FULL_TIME,
        contract_start=date(2024, 7, 1),
        manager=tech_manager,
    )

    ensure_user(
        email="liam.perera@surge.global",
        full_name="Liam Perera",
        role=UserRole.EMPLOYEE,
        dept_code=DepartmentCode.DESIGN,
        job_title="Product Designer",
        employment_type=EmploymentType.PART_TIME,
        contract_start=date(2025, 2, 1),
        manager=design_manager,
    )
    nina_pm = ensure_user(
        email="nina.kaur@surge.global",
        full_name="Nina Kaur",
        role=UserRole.PROJECT_MANAGER,
        dept_code=DepartmentCode.DESIGN,
        job_title="Design Project Manager",
        employment_type=EmploymentType.FULL_TIME,
        contract_start=date(2024, 3, 1),
        manager=design_manager,
    )

    ensure_user(
        email="tara.sen@surge.global",
        full_name="Tara Sen",
        role=UserRole.PROJECT_MANAGER,
        dept_code=DepartmentCode.MARKETING,
        job_title="Campaign Project Manager",
        employment_type=EmploymentType.FULL_TIME,
        contract_start=date(2024, 5, 1),
        manager=marketing_manager,
    )
    ensure_user(
        email="rohan.dias@surge.global",
        full_name="Rohan Dias",
        role=UserRole.EMPLOYEE,
        dept_code=DepartmentCode.MARKETING,
        job_title="Growth Strategist",
        employment_type=EmploymentType.FULL_TIME,
        contract_start=date(2024, 9, 15),
        manager=marketing_manager,
    )

    ensure_user(
        email="malik.fernando@surge.global",
        full_name="Malik Fernando",
        role=UserRole.PROJECT_MANAGER,
        dept_code=DepartmentCode.ROBOTICS,
        job_title="Robotics Program Manager",
        employment_type=EmploymentType.FULL_TIME,
        contract_start=date(2024, 6, 15),
        manager=robotics_manager,
    )
    ensure_user(
        email="devon.silva@surge.global",
        full_name="Devon Silva",
        role=UserRole.EMPLOYEE,
        dept_code=DepartmentCode.ROBOTICS,
        job_title="Autonomous Navigation Consultant",
        employment_type=EmploymentType.CONSULTANT,
        contract_start=date(2026, 6, 1),
        contract_end=date(2027, 6, 1),
        manager=robotics_manager,
    )
    ensure_user(
        email="priya.nair@surge.global",
        full_name="Priya Nair",
        role=UserRole.EMPLOYEE,
        dept_code=DepartmentCode.ROBOTICS,
        job_title="Embedded Robotics Engineer",
        employment_type=EmploymentType.FULL_TIME,
        contract_start=date(2024, 11, 1),
        manager=robotics_manager,
    )

    # 5. Seed one pending HR -> IT onboarding request for live preview
    existing_requests = identity_repo.list_account_requests(db)
    if not existing_requests:
        db.add(
            AccountRequest(
                request_type=AccountRequestType.ONBOARDING.value,
                status=AccountRequestStatus.PENDING.value,
                requested_by_user_id=hr_manager.id,
                payload_json={
                    "email": "zara.menon@surge.global",
                    "full_name": "Zara Menon",
                    "role": UserRole.EMPLOYEE.value,
                    "department_code": DepartmentCode.DESIGN.value,
                    "department_name": "Design",
                    "job_title": "UX Research Intern",
                    "employment_type": EmploymentType.INTERN.value,
                    "weekly_capacity_hours": 30.0,
                    "paid_leave_eligible": True,
                    "contract_start_date": "2026-12-20",
                    "contract_end_date": "2027-06-20",
                },
                reason="New Q1 Design cohort intern approved by HR; awaiting IT credential provisioning.",
            )
        )

    # 6. Seed sample projects (one Leadership-approved active project + one pending confirmation).
    #    The rest of the demo world (Orbit, Lumen, Rover, members, resources) is in seed_demo_world.
    existing_projects = project_repo.list_projects(db)
    if not existing_projects:
        db.add(
            Project(
                # Was TECH-ATLAS until Phase 6: the Jira key (NOVA) and repo (Surge-Global-PPPM/Nova) use Nova.
                # The name stays exactly "Nova" so a meeting titled "NOVA client call" matches it.
                code="TECH-NOVA",
                name="Nova",
                client_name="Nova Retail (fictional)",
                description="Client portal: login, dashboard and account self-service.",
                department_code=DepartmentCode.TECHNOLOGY.value,
                department_name="Technology",
                status=ProjectStatus.ACTIVE.value,
                created_by_user_id=tech_manager.id,
                project_manager_id=alex_pm.id,
                reviewed_by_user_id=leadership_user.id,
                start_date=date(2026, 11, 1),
                end_date=date(2027, 4, 30),
                justification="Signed SOW for Q4–Q2 enterprise cloud delivery.",
                review_note="Approved by Executive Leadership; budget and PM allocation confirmed.",
                reviewed_at=datetime.now(timezone.utc),
            )
        )
        db.add(
            Project(
                code="DES-AURORA",
                name="Aurora Design System & Brand Refresh",
                client_name="Aurora FinTech",
                description="End-to-end component library, accessibility audit, and interactive brand portal.",
                department_code=DepartmentCode.DESIGN.value,
                department_name="Design",
                status=ProjectStatus.PENDING_APPROVAL.value,
                created_by_user_id=design_manager.id,
                project_manager_id=nina_pm.id,
                start_date=date(2027, 1, 5),
                end_date=date(2027, 3, 31),
                justification="New Q1 Design engagement requested by Aurora FinTech; Nina Kaur assigned to lead delivery.",
            )
        )

    db.commit()


# ---------- Demo world (US32, sprint-1-flow-concept.md section 8.1) ----------

# PLACEHOLDERS: replace with the real GitHub logins and Jira account IDs from Methul
# (jira-setup-guide.md step 4), then reset the database. Link a real person's account through Connect GitHub instead.
# The replay fixtures use @github / @jira tokens, so this dict is the only place to edit.
DEMO_TOOL_ACCOUNTS: dict[str, dict[str, str]] = {
    "maya.fernando@surge.global": {"github": "demo-maya", "jira": "demo-jira-maya"},
    "liam.perera@surge.global": {"jira": "demo-jira-liam"},
    "priya.nair@surge.global": {"github": "demo-priya", "jira": "demo-jira-priya"},
    "devon.silva@surge.global": {"github": "demo-devon", "jira": "demo-jira-devon"},
}

# (code, name, department, sector manager email, PM email, client, description, start date)
_DEMO_PROJECTS = [
    ("TECH-ORBIT", "Orbit", DepartmentCode.TECHNOLOGY, "tech.manager@surge.global", "alex.rivera@surge.global",
     "Orbit Field Services (fictional)", "Field-service mobile app for technicians.", date(2026, 11, 1)),
    ("DES-LUMEN", "Lumen", DepartmentCode.DESIGN, "design.manager@surge.global", "nina.kaur@surge.global",
     "Lumen Studios (fictional)", "Brand refresh: identity, guidelines and templates.", date(2026, 11, 1)),
    ("ROB-ROVER", "Rover", DepartmentCode.ROBOTICS, "robotics.manager@surge.global", "malik.fernando@surge.global",
     "Rover Logistics (fictional)", "Warehouse robot: navigation firmware and simulation.", date(2026, 11, 1)),
]

# Daniel Okafor (Nova) and Zara Menon (Lumen) join live in the demo script (8.3), so they are not seeded.
_DEMO_MEMBERS = {
    "TECH-NOVA": ["maya.fernando@surge.global"],
    "TECH-ORBIT": ["maya.fernando@surge.global"],
    "DES-LUMEN": ["liam.perera@surge.global"],
    "ROB-ROVER": ["devon.silva@surge.global", "priya.nair@surge.global"],
}

# shared-ui is on both Nova and Orbit on purpose: its commits are "ambiguous" (8.1).
_DEMO_RESOURCES = {
    "TECH-NOVA": [("jira_project", "NOVA"), ("github_repo", "Surge-Global-PPPM/Nova"),
                  ("github_repo", "Surge-Global-PPPM/shared-ui"), ("test_environment", "nova-staging")],
    "TECH-ORBIT": [("jira_project", "ORB"), ("github_repo", "Surge-Global-PPPM/orbit-app"),
                   ("github_repo", "Surge-Global-PPPM/shared-ui")],
    "DES-LUMEN": [("jira_project", "LUM")],
    "ROB-ROVER": [("jira_project", "ROV"), ("github_repo", "Surge-Global-PPPM/rover-firmware")],
}

# Only holidays on the same calendar date every year. Poya days, Tamil Thai Pongal, Sinhala and Tamil
# New Year, Vesak, Eid and Deepavali move, so HR enters them from the official gazette.
_DEMO_HOLIDAYS = [(2, 4, "Independence Day"), (5, 1, "May Day"), (12, 25, "Christmas Day")]

# (email, type code, year, hours, reason)
_DEMO_LEAVE_ADJUSTMENTS = [
    ("daniel.okafor@surge.global", "annual", 2027, Decimal(-16), "Opening balance: 2 days agreed before the app."),
    ("maya.fernando@surge.global", "annual", 2027, Decimal(6), "One day carried over from 2026."),
]


def seed_demo_world(db: Session) -> None:
    """
    Idempotently adds the demo projects, memberships, resources and tool accounts on top of
    seed_surge_organization. Every row is added only if missing. A database seeded before the
    TECH-ATLAS -> TECH-NOVA rename has no Nova: it is left alone and must be reset.
    """
    nova = project_repo.get_by_code(db, "TECH-NOVA")
    if nova is None:
        logger.warning("Demo world skipped: TECH-NOVA not found. Reset the database (docs/deployment.md section 8).")
        return
    user = lambda email: identity_repo.get_user_by_email(db, email)
    leadership = user("elena.vance@surge.global")

    projects = {"TECH-NOVA": nova}
    for code, name, dept, manager_email, pm_email, client, description, start in _DEMO_PROJECTS:
        project = project_repo.get_by_code(db, code)
        if project is None:
            project = Project(
                code=code,
                name=name,
                client_name=client,
                description=description,
                department_code=dept.value,
                department_name=dept.value.capitalize(),
                status=ProjectStatus.ACTIVE.value,
                created_by_user_id=user(manager_email).id,
                project_manager_id=user(pm_email).id,
                reviewed_by_user_id=leadership.id,
                start_date=start,
                end_date=date(2027, 6, 30),
                justification="Fictional demo project (sprint-1-flow-concept.md 8.1).",
                review_note="Approved for the Sprint 1 demo.",
                reviewed_at=datetime.now(timezone.utc),
            )
            db.add(project)
            db.flush()
        projects[code] = project

    for code, emails in _DEMO_MEMBERS.items():
        project = projects[code]
        member_ids = {m.user_id for m in project_repo.list_memberships(db, project_id=project.id)}
        for email in emails:
            member = user(email)
            if member.id not in member_ids:
                # Start on the project's start date so any replayed week is covered.
                db.add(ProjectMembership(
                    project_id=project.id,
                    user_id=member.id,
                    start_date=project.start_date,
                    created_by_user_id=project.created_by_user_id,
                ))

    for code, resources in _DEMO_RESOURCES.items():
        project = projects[code]
        for kind, ref in resources:
            if project_repo.find_resource(db, project_id=project.id, kind=kind, ref=ref) is None:
                db.add(ProjectResource(
                    project_id=project.id,
                    kind=kind,
                    ref=normalize_ref(kind, ref),
                    created_by_user_id=project.project_manager_id,
                ))

    for email, accounts in DEMO_TOOL_ACCOUNTS.items():
        person = user(email)
        for provider, handle in accounts.items():
            # One account per person per tool, and a handle belongs to one person.
            if project_repo.get_linked_identity(db, user_id=person.id, provider=provider) is None and \
                    project_repo.find_identity_by_handle(db, provider=provider, handle=handle) is None:
                db.add(ExternalIdentity(user_id=person.id, provider=provider, handle=normalize_handle(provider, handle)))
        db.flush()  # the next person's handle check must see this one

    seed_leave_defaults(db, business_today())
    for year in (2026, 2027):
        for month, day, name in _DEMO_HOLIDAYS:
            if leave_repo.get_holiday_on(db, date(year, month, day)) is None:
                db.add(LeaveHoliday(day=date(year, month, day), name=name))
    for email, code, year, hours, reason in _DEMO_LEAVE_ADJUSTMENTS:
        if not leave_repo.list_adjustments(db, user_id=user(email).id, year=year):
            db.add(LeaveAdjustment(
                user_id=user(email).id,
                type_id=leave_repo.get_type_by_code(db, code).id,
                year=year,
                hours=hours,
                reason=reason,
                created_by_user_id=user("hr.manager@surge.global").id,
            ))

    db.commit()
