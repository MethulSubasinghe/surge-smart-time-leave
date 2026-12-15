export type DepartmentCode =
  | "design"
  | "marketing"
  | "technology"
  | "robotics"
  | "hr"
  | "it"
  | "leadership";

export type DepartmentKind = "sector" | "internal";

export type UserRole = "leadership" | "manager" | "employee";

export type EmploymentType = "full_time" | "part_time" | "intern" | "consultant";

export interface PrivacySettings {
  timesheet_suggestions_enabled: boolean;
  calendar_enabled: boolean;
  github_enabled: boolean;
  jira_enabled: boolean;
  share_activity_titles_with_manager: boolean;
  updated_at?: string | null;
}

export interface PmElevation {
  id: string;
  user_id: string;
  user_name: string;
  user_email: string;
  department_code: DepartmentCode;
  department_name: string;
  granted_by_manager_id: string;
  granted_by_manager_name: string;
  project_scope_code: string;
  project_scope_name: string;
  project_id?: string | null;
  is_active: boolean;
  granted_at: string;
  revoked_at?: string | null;
}

export interface UserCapabilities {
  can_manage_users: boolean;
  can_edit_users: boolean;
  can_submit_account_requests: boolean;
  can_review_account_requests: boolean;
  can_run_security_ops: boolean;
  can_view_audit_logs: boolean;
  can_view_full_directory: boolean;
  can_grant_pm_elevation: boolean;
  can_export_payroll: boolean;
  can_view_team_capacity: boolean;
  is_project_manager: boolean;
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
  last_login_at?: string | null;
  created_at: string;
  active_pm_elevations: PmElevation[];
  privacy?: PrivacySettings | null;
  capabilities: UserCapabilities;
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
