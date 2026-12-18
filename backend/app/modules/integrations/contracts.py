"""
Public contract facade for modules/integrations.

Downstream modules (projects, timesheets) MUST import only from this module
instead of touching integrations tables or encrypted credentials directly.
"""

from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from app.modules.integrations.activity_fetcher import (
    ActivityFetchResult,
    RawActivityLogDTO,
    fetch_user_activity_logs,
)
from app.modules.integrations.models import ConnectionStatus, WorktoolProvider
from app.modules.integrations.repository import integrations_repo
from app.modules.integrations.service import (
    JiraProjectDTO,
    JiraSpaceMemberDTO,
    ProvisioningOutcome,
    integrations_service,
)


@dataclass(frozen=True)
class OrgWorktoolStatusDTO:
    provider: str
    display_name: str
    is_connected: bool
    target_label: str


class IntegrationsContract:
    def get_provider_status(self, db: Session, provider: str) -> OrgWorktoolStatusDTO:
        prov_enum = WorktoolProvider(provider)
        row = integrations_repo.get_by_provider(db, prov_enum.value)
        is_connected = bool(row and row.status == ConnectionStatus.CONNECTED.value)
        return OrgWorktoolStatusDTO(
            provider=prov_enum.value,
            display_name=row.display_name if row else prov_enum.value,
            is_connected=is_connected,
            target_label=(row.base_url or row.organization_name) if row and is_connected else "",
        )

    def fetch_jira_projects(self, db: Session) -> list[JiraProjectDTO]:
        return integrations_service.fetch_jira_projects(db)

    def list_github_repos(self, db: Session) -> list[str]:
        return integrations_service.list_github_repos(db)

    def fetch_user_activity_logs(
        self,
        db: Session,
        *,
        user_id: str,
        start_date: date,
        end_date: date,
        allowed_jira_project_keys: list[str] | None = None,
        allowed_github_repos: list[str] | None = None,
    ) -> ActivityFetchResult:
        return fetch_user_activity_logs(
            db,
            user_id=user_id,
            start_date=start_date,
            end_date=end_date,
            allowed_jira_project_keys=allowed_jira_project_keys,
            allowed_github_repos=allowed_github_repos,
        )

    def provision_project_resource_access(
        self,
        db: Session,
        *,
        provider: str,
        target_email: str,
        resource_identifier: str,
        access_level: str,
        external_username: str = "",
    ) -> ProvisioningOutcome:
        return integrations_service.provision_resource_access(
            db,
            provider=WorktoolProvider(provider),
            target_email=target_email,
            resource_identifier=resource_identifier,
            access_level=access_level,
            external_username=external_username,
        )


integrations_contract = IntegrationsContract()

__all__ = [
    "ActivityFetchResult",
    "IntegrationsContract",
    "JiraProjectDTO",
    "JiraSpaceMemberDTO",
    "OrgWorktoolStatusDTO",
    "ProvisioningOutcome",
    "RawActivityLogDTO",
    "integrations_contract",
]
