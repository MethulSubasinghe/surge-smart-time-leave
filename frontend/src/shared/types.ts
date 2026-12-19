export type DepartmentCode =
  | "design"
  | "marketing"
  | "technology"
  | "robotics"
  | "hr"
  | "it"
  | "leadership";

export type DepartmentKind = "sector" | "internal";

export type UserRole = "leadership" | "manager" | "project_manager" | "employee";

export type EmploymentType = "full_time" | "part_time" | "intern" | "consultant";

export const ROLE_LABELS: Record<UserRole, string> = {
  leadership: "Leadership",
  manager: "Manager",
  project_manager: "Project Manager",
  employee: "Employee",
};

export const SECTOR_CODES: DepartmentCode[] = ["design", "marketing", "technology", "robotics"];

export interface PrivacySettings {
  timesheet_suggestions_enabled: boolean;
  calendar_enabled: boolean;
  github_enabled: boolean;
  jira_enabled: boolean;
  share_activity_titles_with_manager: boolean;
  updated_at?: string | null;
}

export interface UserCapabilities {
  can_manage_users: boolean;
  can_edit_users: boolean;
  can_submit_account_requests: boolean;
  can_review_account_requests: boolean;
  can_run_security_ops: boolean;
  can_manage_integrations: boolean;
  can_view_audit_logs: boolean;
  can_view_full_directory: boolean;
  can_export_payroll: boolean;
  is_project_manager: boolean;
  can_import_jira_projects: boolean;
  can_view_projects: boolean;
  can_approve_timesheets?: boolean;
}

export interface User {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
  department_code: DepartmentCode;
  department_name: string;
  department_kind: DepartmentKind;
  job_title: string;
  employment_type: EmploymentType;
  weekly_capacity_hours: number;
  paid_leave_eligible: boolean;
  contract_start_date?: string | null;
  contract_end_date?: string | null;
  manager_id?: string | null;
  manager_name?: string | null;
  is_active: boolean;
  is_locked: boolean;
  locked_until?: string | null;
  failed_login_attempts: number;
  auth_provider?: string;
  google_linked?: boolean;
  avatar_url?: string;
  jira_site_linked?: boolean;
  jira_account_id?: string;
  github_org_linked?: boolean;
  github_username?: string;
  last_login_at?: string | null;
  created_at: string;
  privacy?: PrivacySettings | null;
  capabilities: UserCapabilities;
}

export interface GoogleAuthConfig {
  configured: boolean;
  redirect_uri: string;
  allowed_domains: string[];
  personal_accounts_allowed: boolean;
}

export interface TokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
  user: User;
}

export interface DemoAccount {
  email: string;
  full_name: string;
  role: UserRole;
  department_code: DepartmentCode;
  department_name: string;
  job_title: string;
  employment_type: EmploymentType;
  weekly_capacity_hours: number;
  badge: string;
  summary: string;
}

export interface SessionInfo {
  id: string;
  user_agent: string;
  ip_address: string;
  created_at: string;
  expires_at: string;
  is_current: boolean;
}

export interface DepartmentSummary {
  id: string;
  code: DepartmentCode;
  name: string;
  kind: DepartmentKind;
  has_manager: boolean;
  description: string;
  manager_id?: string | null;
  manager_name?: string | null;
  manager_email?: string | null;
  active_employee_count: number;
  active_pm_count: number;
  total_contracted_hours: number;
}

export type AccountRequestType = "onboarding" | "deactivation" | "reactivation";
export type AccountRequestStatus = "pending" | "approved" | "rejected" | "cancelled";

export interface AccountRequest {
  id: string;
  request_type: AccountRequestType;
  status: AccountRequestStatus;
  requested_by_user_id: string;
  requested_by_name: string;
  requested_by_email: string;
  reviewed_by_user_id?: string | null;
  reviewed_by_name?: string | null;
  target_user_id?: string | null;
  target_user_name?: string | null;
  target_user_email?: string | null;
  payload_json: Record<string, unknown>;
  reason: string;
  review_note: string;
  created_at: string;
  reviewed_at?: string | null;
}

export interface AuditLogEntry {
  id: string;
  event_type: string;
  actor_user_id?: string | null;
  actor_email?: string | null;
  target_user_id?: string | null;
  ip_address: string;
  user_agent: string;
  status: "success" | "failure" | "denied";
  detail: string;
  metadata_json: Record<string, unknown>;
  created_at: string;
}

export const EMPLOYMENT_DEFAULTS: Record<EmploymentType, { hours: number; label: string; paidLeave: boolean }> = {
  full_time: { hours: 40, label: "Full-Time", paidLeave: true },
  part_time: { hours: 20, label: "Part-Time", paidLeave: true },
  intern: { hours: 30, label: "Intern", paidLeave: true },
  consultant: { hours: 40, label: "Consultant", paidLeave: false },
};

export type ProjectStatus = "active" | "archived";

export interface JiraCatalogProject {
  jira_project_id: string;
  key: string;
  name: string;
  description: string;
  project_type: string;
  lead_name: string;
  jira_url: string;
  atlassian_team_name?: string;
  inferred_sector_code?: string;
  matched_github_repo?: string;
  already_imported: boolean;
  imported_department_name?: string | null;
}

export interface JiraAutoSyncResult {
  imported_count: number;
  updated_count: number;
  unmatched_keys: string[];
  projects: Project[];
}

export interface ProjectManagerOption {
  id: string;
  email: string;
  full_name: string;
  department_code: DepartmentCode;
  department_name: string;
  weekly_capacity_hours: number;
}

export interface Project {
  id: string;
  code: string;
  jira_project_id: string;
  name: string;
  description: string;
  jira_project_type: string;
  jira_lead_name: string;
  jira_url: string;
  atlassian_team_name?: string;
  github_repo: string;
  department_code: DepartmentCode;
  department_name: string;
  status: ProjectStatus;
  imported_by_user_id: string;
  imported_by_name: string;
  imported_by_email: string;
  project_manager_id: string;
  project_manager_name: string;
  project_manager_email: string;
  pm_detected?: boolean;
  last_synced_at: string;
  created_at: string;
  updated_at: string;
  member_count: number;
  pending_access_request_count: number;
}

export type WorktoolProvider = "jira" | "github" | "google_calendar";
export type ConnectionStatus = "disconnected" | "connected" | "error";

export interface OrgConnection {
  provider: WorktoolProvider;
  display_name: string;
  status: ConnectionStatus;
  base_url: string;
  organization_name: string;
  account_email: string;
  auth_mode: "api_token" | "oauth2" | "service_account";
  has_secret: boolean;
  secret_hint: string;
  has_secondary_secret: boolean;
  secondary_secret_hint: string;
  config_json: Record<string, unknown>;
  connected_by_user_id?: string | null;
  connected_by_name?: string | null;
  last_tested_at?: string | null;
  last_test_status: string;
  last_test_message: string;
  updated_at?: string | null;
}

export interface OrgConnectionPublicStatus {
  provider: WorktoolProvider;
  display_name: string;
  status: ConnectionStatus;
  target_label: string;
  discovered_resources: string[];
}

export interface ConnectionTestResult {
  provider: WorktoolProvider;
  reachable: boolean;
  status: ConnectionStatus;
  message: string;
  discovered_resources: string[];
  tested_at: string;
}

export interface UserCalendarConnection {
  provider: WorktoolProvider;
  display_name: string;
  oauth_configured: boolean;
  status: ConnectionStatus;
  account_email: string;
  filter_keyword: string;
  surge_calendar_found: boolean;
  surge_calendar_name: string;
  last_synced_at?: string | null;
  last_sync_message: string;
}

export interface SectorEmployeeOption {
  id: string;
  email: string;
  full_name: string;
  role: UserRole;
  department_code: DepartmentCode;
  department_name: string;
  employment_type: EmploymentType;
  weekly_capacity_hours: number;
}

export interface ProjectMember {
  id: string;
  project_id: string;
  user_id: string;
  user_name: string;
  user_email: string;
  user_role: UserRole;
  employment_type: EmploymentType;
  weekly_capacity_hours: number;
  role_on_project: string;
  assigned_by_user_id: string;
  assigned_by_name: string;
  is_active: boolean;
  assigned_at: string;
}

export type ResourceAccessLevel = "read" | "write" | "admin";
export type ResourceAccessStatus = "pending" | "granted" | "rejected" | "revoked" | "cancelled";

export interface ResourceAccessRequest {
  id: string;
  project_id: string;
  project_code: string;
  project_name: string;
  department_code: DepartmentCode;
  department_name: string;
  target_user_id: string;
  target_user_name: string;
  target_user_email: string;
  requested_by_pm_id: string;
  requested_by_pm_name: string;
  reviewed_by_it_id?: string | null;
  reviewed_by_it_name?: string | null;
  provider: WorktoolProvider;
  resource_identifier: string;
  access_level: ResourceAccessLevel;
  external_username: string;
  justification: string;
  status: ResourceAccessStatus;
  worktool_sync_status: string;
  worktool_sync_detail: string;
  review_note: string;
  created_at: string;
  reviewed_at?: string | null;
}

export type TimesheetStatus =
  | "draft"
  | "submitted"
  | "partially_approved"
  | "approved"
  | "changes_requested";

export type SliceStatus = "pending" | "approved" | "rejected";

export type EntrySource =
  | "manual"
  | "jira"
  | "github"
  | "jira_github"
  | "google_calendar"
  | "surge_portal";

export interface TimesheetProjectOption {
  id: string;
  code: string;
  name: string;
  github_repo: string;
  project_manager_name: string;
  pm_detected: boolean;
}

export interface ActivityEvidenceItem {
  external_id?: string;
  provider: string;
  title: string;
  project_hint?: string;
  started_at: string;
  ended_at?: string | null;
  duration_minutes?: number | null;
  url?: string;
  kind?: string;
  detail?: string;
  metadata?: Record<string, unknown>;
  session_index?: number;
  session_count?: number;
  session_started_at?: string | null;
  session_ended_at?: string | null;
  session_duration_seconds?: number | null;
}

export interface TimesheetEntry {
  id: string;
  timesheet_id: string;
  entry_date: string;
  project_id?: string | null;
  project_code: string;
  project_name: string;
  task_key: string;
  title: string;
  notes: string;
  hours: number;
  source: EntrySource;
  is_suggested: boolean;
  user_edited: boolean;
  evidence_json: ActivityEvidenceItem[];
  approval_slice_id?: string | null;
  slice_status?: SliceStatus | null;
  locked: boolean;
}

export interface ApprovalSliceSummary {
  id: string;
  scope_type: string;
  project_id?: string | null;
  project_code: string;
  project_name: string;
  approver_user_id?: string | null;
  approver_name: string;
  approver_role: string;
  status: SliceStatus;
  total_hours: number;
  decision_note: string;
  decided_by_name?: string | null;
  decided_at?: string | null;
}

export interface Timesheet {
  id: string;
  user_id: string;
  employee_name: string;
  employee_email: string;
  department_name: string;
  weekly_capacity_hours: number;
  week_start_date: string;
  week_end_date: string;
  status: TimesheetStatus;
  total_hours: number;
  suggestions_enabled: boolean;
  warnings: string[];
  available_projects: TimesheetProjectOption[];
  entries: TimesheetEntry[];
  slices: ApprovalSliceSummary[];
  submitted_at?: string | null;
  updated_at: string;
  is_current_week: boolean;
  friday_only_submission: boolean;
  can_submit_today: boolean;
  submission_blocked_reason: string;
}

export interface TimesheetPolicy {
  friday_only_submission: boolean;
  is_friday_today: boolean;
  can_submit_today: boolean;
  updated_at: string;
}

export interface ApprovalSliceDetail {
  id: string;
  timesheet_id: string;
  employee_id: string;
  employee_name: string;
  employee_email: string;
  employee_department: string;
  employee_role: string;
  weekly_capacity_hours: number;
  week_start_date: string;
  week_end_date: string;
  scope_type: string;
  project_id?: string | null;
  project_code: string;
  project_name: string;
  approver_role: string;
  approver_name: string;
  status: SliceStatus;
  total_hours: number;
  decision_note: string;
  decided_by_name?: string | null;
  decided_at?: string | null;
  titles_hidden_by_privacy: boolean;
  entries: TimesheetEntry[];
}
