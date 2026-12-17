from datetime import date, datetime, timezone

from sqlalchemy.orm import Session

from app.core.security import encrypt_secret, hash_password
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
from app.modules.integrations.models import (
    ConnectionStatus,
    OrgWorktoolConnection,
    WorktoolProvider,
)
from app.modules.integrations.repository import integrations_repo
from app.modules.projects.models import (
    Project,
    ProjectMember,
    ProjectResourceAccessRequest,
    ProjectStatus,
    ResourceAccessLevel,
    ResourceAccessStatus,
)
from app.modules.projects.repository import project_repo

DEFAULT_DEMO_PASSWORD = "SurgeGlobal2026!"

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

    demo_pw_hash = hash_password(DEFAULT_DEMO_PASSWORD)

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
    maya_emp = ensure_user(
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
    daniel_emp = ensure_user(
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

    # 6. Seed IT company worktool connections (Jira & GitHub demo-connected; Calendar ready for IT setup)
    existing_conns = integrations_repo.list_connections(db)
    if not existing_conns:
        db.add(
            OrgWorktoolConnection(
                provider=WorktoolProvider.JIRA.value,
                display_name="Surge Jira Cloud",
                status=ConnectionStatus.CONNECTED.value,
                base_url="https://surgeglobal.atlassian.net",
                organization_name="surgeglobal",
                account_email="it-integrations@surge.global",
                auth_mode="api_token",
                secret_encrypted=encrypt_secret("demo-jira-api-token-replace-with-live-key"),
                secret_hint="••••••••-key",
                config_json={
                    "default_project_key": "ATLAS",
                    "discovered_resources": ["ATLAS: ATLAS Cloud Platform", "DSYS: Design System"],
                },
                connected_by_user_id=it_manager.id,
                last_test_status="demo",
                last_test_message="Demo connection seeded — update with live Atlassian API token and click Test Connection.",
            )
        )
        db.add(
            OrgWorktoolConnection(
                provider=WorktoolProvider.GITHUB.value,
                display_name="Surge GitHub Organization",
                status=ConnectionStatus.CONNECTED.value,
                base_url="https://api.github.com",
                organization_name="surge-global",
                account_email="it-integrations@surge.global",
                auth_mode="api_token",
                secret_encrypted=encrypt_secret("ghp_demo_org_token_replace_with_live_pat"),
                secret_hint="••••••••_pat",
                config_json={
                    "discovered_resources": [
                        "surge-global/atlas-api",
                        "surge-global/atlas-web",
                        "surge-global/design-tokens",
                    ]
                },
                connected_by_user_id=it_manager.id,
                last_test_status="demo",
                last_test_message="Demo connection seeded — update with live GitHub org PAT and click Test Connection.",
            )
        )
        db.flush()

    # 7. Seed sample projects (one Leadership-approved active project + one pending confirmation)
    existing_projects = project_repo.list_projects(db)
    if not existing_projects:
        atlas = Project(
            code="TECH-ATLAS",
            name="ATLAS Cloud Platform Modernization",
            client_name="Surge Enterprise Client",
            description="Core API modernization, zero-downtime Postgres migration, and telemetry rollout.",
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
        db.add(atlas)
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
        db.flush()

        # Assign Daniel Okafor & Maya Fernando to active TECH-ATLAS project
        db.add(
            ProjectMember(
                project_id=atlas.id,
                user_id=daniel_emp.id,
                role_on_project="Lead Backend Engineer",
                assigned_by_user_id=tech_manager.id,
                is_active=True,
            )
        )
        db.add(
            ProjectMember(
                project_id=atlas.id,
                user_id=maya_emp.id,
                role_on_project="Backend Engineering Intern",
                assigned_by_user_id=tech_manager.id,
                is_active=True,
            )
        )

        # Seed one pending PM -> IT Resource Access request for Maya on GitHub
        db.add(
            ProjectResourceAccessRequest(
                project_id=atlas.id,
                target_user_id=maya_emp.id,
                requested_by_pm_id=alex_pm.id,
                provider=WorktoolProvider.GITHUB.value,
                resource_identifier="surge-global/atlas-api",
                access_level=ResourceAccessLevel.WRITE.value,
                external_username="maya-surge",
                justification="Assigned to TECH-ATLAS API sprint; requires push access to feature branches.",
                status=ResourceAccessStatus.PENDING.value,
            )
        )

    db.commit()
