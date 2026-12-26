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
  updated_at?: string | null;
}

export interface UserCapabilities {
  can_manage_users: boolean;
  can_edit_users: boolean;
  can_submit_account_requests: boolean;
  can_review_account_requests: boolean;
  can_run_security_ops: boolean;
  can_view_audit_logs: boolean;
  can_view_full_directory: boolean;
  can_export_payroll: boolean;
  is_project_manager: boolean;
  can_create_projects: boolean;
  can_approve_projects: boolean;
  can_view_projects: boolean;
  can_review_access_requests: boolean;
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
  privacy?: PrivacySettings | null;
  capabilities: UserCapabilities;
}

export interface TokenResponse {
  access_token: string;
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

export type ProjectStatus = "pending_approval" | "active" | "rejected" | "cancelled" | "closed";

export interface ProjectManagerOption {
  id: string;
  email: string;
  full_name: string;
  department_code: DepartmentCode;
  department_name: string;
  weekly_capacity_hours: number;
}

// GET /api/projects/mine: projects the caller is a member of on a date.
export interface ProjectBrief {
  id: string;
  code: string;
  name: string;
}

export interface Project {
  id: string;
  code: string;
  name: string;
  client_name: string;
  description: string;
  department_code: DepartmentCode;
  department_name: string;
  status: ProjectStatus;
  created_by_user_id: string;
  created_by_name: string;
  created_by_email: string;
  project_manager_id: string;
  project_manager_name: string;
  project_manager_email: string;
  reviewed_by_user_id?: string | null;
  reviewed_by_name?: string | null;
  start_date?: string | null;
  end_date?: string | null;
  justification: string;
  review_note: string;
  reviewed_at?: string | null;
  created_at: string;
  updated_at: string;
}

export type MembershipStatus = "active" | "ended";

export interface ProjectMembership {
  id: string;
  project_id: string;
  user_id: string;
  user_name: string;
  user_email: string;
  start_date: string;
  end_date?: string | null;
  status: MembershipStatus;
  created_by_user_id: string;
  created_at: string;
}

// GET /api/me/allocations?week_start=
export interface MyAllocation {
  project_id: string;
  project_code: string;
  project_name: string;
  hours: number;
}

// GET/PUT /api/projects/{id}/allocations?week_start=
export interface MemberAllocation {
  user_id: string;
  user_name: string;
  hours: number | null; // null = not set
  weekly_capacity_hours: number;
  total_allocated_hours: number; // over all projects that week, this one included
}

export interface ProjectAllocations {
  project_id: string;
  week_start: string;
  members: MemberAllocation[];
}

export type ResourceKind =
  | "jira_project"
  | "github_repo"
  | "slack_channel"
  | "workspace"
  | "test_environment"
  | "design_file";

export const RESOURCE_KIND_LABELS: Record<ResourceKind, string> = {
  jira_project: "Jira project",
  github_repo: "GitHub repo",
  slack_channel: "Slack channel",
  workspace: "Workspace",
  test_environment: "Test environment",
  design_file: "Design file",
};

export type ResourceStatus = "active" | "retired";

export interface ProjectResource {
  id: string;
  project_id: string;
  kind: ResourceKind;
  ref: string;
  status: ResourceStatus;
  created_by_user_id: string;
  created_at: string;
}

export type AccessRequestStatus = "pending" | "approved" | "rejected" | "cancelled";

export interface AccessRequest {
  id: string;
  type: "grant" | "revoke";
  status: AccessRequestStatus;
  project_id: string;
  project_code: string;
  resource_id: string;
  resource_kind: ResourceKind;
  resource_ref: string;
  target_user_id: string;
  target_user_name: string;
  requested_by_user_id: string | null; // null on a revoke: the app raised it, the name is "System"
  requested_by_name: string;
  reviewed_by_user_id?: string | null;
  reason: string;
  manual_step?: string | null; // only in IT's queue, on a pending revoke: what IT does by hand in the tool
  review_note: string;
  expires_at?: string | null;
  created_at: string;
  reviewed_at?: string | null;
  account_linked: boolean; // false on an approved GitHub/Jira grant = waiting for the person to connect
}

// ---------- Timesheets (backend/app/modules/timesheets/schemas.py) ----------

export type TimesheetStatus = "draft" | "submitted" | "pm_approved" | "approved" | "returned";
export type TimesheetLineSource = "calendar" | "jira" | "github" | "app" | "manual";
export type TimesheetLineStatus = "suggested" | "confirmed" | "edited" | "removed";

export interface TimesheetLine {
  id: string;
  day: string;
  project_id: string | null;
  type: string;
  hours: number;
  source: TimesheetLineSource;
  status: TimesheetLineStatus;
  was_hours: number | null;
  note: string;
  evidence_ids: string[];
  flags: string[]; // did_you_attend | weak | overlap | estimate | overtime
  overtime: boolean; // the note is then the required reason
}

// Leave or a holiday on one day: never the type of leave or a reason, because approvers see it too.
export interface TimeOff {
  day: string;
  kind: "leave" | "holiday";
  hours: number;
  start: string;
  end: string;
}

export interface TimesheetDay {
  day: string;
  cap_hours: number; // what is left for work after time off
  total_hours: number; // normal hours only
  unassigned_hours: number;
  overtime_hours: number;
}

export interface TimesheetGroup {
  project_id: string | null; // null = Internal
  name: string;
  lines: TimesheetLine[];
}

export interface Timesheet {
  id: string;
  user_id: string;
  week_start: string;
  status: TimesheetStatus;
  submitted_at: string | null;
  return_reason: string;
  normal_hours: number;
  overtime_hours: number;
  days: TimesheetDay[];
  groups: TimesheetGroup[];
  allocations?: ProjectHours[]; // missing from an API older than this page
  time_off?: TimeOff[]; // missing from an API older than this page
  evidence_notes: Record<string, EvidenceNote>; // evidence id -> why it is on no line
}

export type EvidenceNote =
  | "too_short" | "outside_hours" | "overlap" | "in_block" | "day_full" | "weekend" | "not_attending" | "covered" | "locked"
  | "on_leave" | "holiday";

// Planned next to actual hours on one project.
export interface ProjectHours {
  project_id: string;
  project_code: string;
  name: string;
  allocated_hours: number | null; // null = not set
  actual_hours: number;
  variance_reason: string | null;
}

// A project whose hours differ too much from the plan, as the submit 422 names it.
export interface VarianceQuestion {
  project_id: string;
  name: string;
  allocated: number;
  actual: number;
}

// GET/PUT /api/settings/variance (HR only).
export interface VarianceSettings {
  hours: number;
  percent: number;
}

// Body of the submit 422: per-day problems and projects that need a reason.
export interface TimesheetSubmitProblems {
  message: string;
  // over_cap | unanswered_meeting | unassigned | leave_changed | overtime_on_leave | over_total
  days: { day: string; flags: string[] }[];
  projects?: VarianceQuestion[];
}

// ---------- Evidence (backend/app/modules/integrations/schemas.py) ----------

export type EvidenceMatchStatus = "matched" | "needs_project" | "ambiguous" | "dismissed" | "internal";

export interface Evidence {
  id: string;
  external_event_id: string;
  source: "github" | "jira" | "calendar" | "app";
  event_type: "commit" | "pull_request" | "review" | "issue_transition" | "meeting" | "app_action";
  external_actor: string;
  resource_ref: string;
  occurred_at: string;
  ends_at: string | null;
  response: string | null;
  status_from: string | null;
  status_to: string | null;
  detail: string;
  project_id: string | null;
  match_status: EvidenceMatchStatus;
  is_demo: boolean;
}

// GET /api/integrations/sources/me: the employee's own view of each source.
export type SyncErrorCode =
  | "file_too_large"
  | "not_a_calendar"
  | "import_conflict"
  | "unexpected"
  | "google_access_ended"
  | "google_permission"
  | "google_rate_limited"
  | "google_unavailable"
  | "google_setup";

export type RecoveryAction =
  | "turn_on_collection"
  | "connect_account"
  | "ask_it_to_link"
  | "export_shorter_period"
  | "choose_ics_file"
  | "try_again"
  | "reconnect_calendar"
  | "try_again_later"
  | "ask_it";

export type LeaveEntryStatus = "pending" | "written" | "failed";

// Approved leave in the person's own Google Calendar.
export interface CalendarLeave {
  enabled: boolean;
  last_sync_at: string | null;
  last_attempt_at: string | null;
  last_error_code: SyncErrorCode | null;
  recovery_action: RecoveryAction | null;
  requests: { leave_request_id: string; status: LeaveEntryStatus }[]; // while enabled is false: still to be removed
}

// The person's own live Google Calendar.
export interface LiveCalendar {
  available: boolean; // this app has Google credentials
  connected: boolean;
  connected_at: string | null;
  last_sync_at: string | null;
  last_attempt_at: string | null;
  last_error_code: SyncErrorCode | null;
  recovery_action: RecoveryAction | null;
  period_start: string;
  period_end: string;
  leave: CalendarLeave;
}

export interface SourceInfo {
  source: Exclude<Evidence["source"], "app">; // app activity has no source switch of its own
  enabled: boolean;
  fields_collected: string[];
  purpose: string;
  last_import_at: string | null; // GitHub and Jira: last activity received
  last_attempt_at: string | null; // calendar file only
  last_error_code: SyncErrorCode | null; // null = the last import worked
  recovery_action: RecoveryAction | null; // null = nothing to do
  has_demo_data: boolean;
  connect_available: boolean; // always false for the calendar, which is imported, not connected
  connected: boolean;
  handle: string | null;
  live_calendar: LiveCalendar | null; // calendar only; the fields above are about the .ics file
}

// GET /api/integrations/unknown-accounts (IT only): counts, nothing else.
export interface UnknownAccountCount {
  day: string;
  source: Evidence["source"];
  count: number;
}

// GET /api/external-identities?user_id= (IT only).
export interface ExternalIdentity {
  id: string;
  user_id: string;
  provider: "github" | "jira";
  handle: string;
  email: string | null;
  status: "linked" | "revoked";
  created_at: string;
}

export interface CalendarImportResult {
  imported: number;
  updated: number;
  unchanged: number;
  skipped_cancelled: number;
  skipped_all_day: number;
  skipped_declined: number;
  skipped_not_invited: number;
  skipped_no_end: number;
  skipped_invalid: number;
  skipped_outside_period?: number; // only a sync of the live calendar
}

// ---------- Approvals (timesheets/schemas.py) ----------
// Approver view: hours, notes and source labels only. No evidence ids or `detail`.

export interface ApprovalLine {
  day: string;
  type: string;
  hours: number;
  source_label: string; // from activity | edited (was Xh) | manual
  note: string;
  flags: string[];
  overtime: boolean; // the note is then the reason
}

export interface ApprovalGroup {
  project_id: string | null; // null = Internal
  name: string;
  normal_hours: number;
  overtime_hours: number;
  lines: ApprovalLine[];
}

export interface Approval {
  id: string;
  timesheet_id: string;
  stage: "project" | "final";
  user_id: string;
  employee_name: string;
  week_start: string;
  status: TimesheetStatus;
  submitted_at: string | null;
  groups: ApprovalGroup[]; // can be empty on a project step: hours planned, none logged
  allocations?: ProjectHours[]; // missing from an API older than this page
  time_off?: TimeOff[]; // the same
}

export interface ApprovalDecision {
  id: string;
  decision: string;
  timesheet_id: string;
  timesheet_status: TimesheetStatus;
}

// Approver view of a person's week (integrations/schemas.py): booleans only, never event detail.
export interface EvidencePresence {
  user_id: string;
  week_start: string;
  projects: { project_id: string; project_code: string; days: { day: string; has_evidence: boolean }[] }[];
}

// ---------- Leave (leave/schemas.py) ----------

export interface LeaveType {
  id: string;
  code: string;
  name: string;
  is_paid: boolean;
  balance_limited: boolean;
  request_limit_hours: number | null; // for a 40h week
  is_active: boolean;
}

// HR only, in order of effective_from.
export interface LeavePolicy {
  id: string;
  type_id: string;
  hours_per_year: number; // for a 40h week
  effective_from: string;
  created_by_name: string | null; // null = system default
  created_at: string;
}

export interface Holiday {
  id: string;
  day: string;
  name: string;
}

// HR only.
export interface LeaveAdjustment {
  id: string;
  user_id: string;
  user_name: string;
  type_id: string;
  year: number;
  hours: number; // this person's own hours, not for a 40h week
  reason: string;
  created_by_name: string;
  created_at: string;
}

export interface LeaveBalance {
  type_id: string;
  type_code: string;
  type_name: string;
  is_active: boolean;
  entitlement_hours: number;
  adjustment_hours: number;
  used_hours: number;
  pending_hours: number;
  available_hours: number; // pending already taken off
}

export interface LeaveBalances {
  user_id: string;
  user_name: string;
  year: number;
  paid_leave_eligible: boolean;
  balances: LeaveBalance[];
}

export type LeavePart = "full" | "morning" | "afternoon" | "custom";
export type LeaveRequestStatus =
  | "pending" | "awaiting_signoff" | "approved" | "rejected" | "withdrawn" | "cancellation_requested" | "cancelled";

export interface LeaveDay {
  day: string;
  start_time: string | null; // null on a day that counts no hours
  end_time: string | null;
  hours: number;
  paid_hours: number;
  unpaid_hours: number;
}

// One balance year of a request.
export interface BalanceChange {
  year: number;
  before_hours: number;
  after_hours: number;
}

interface LeavePeriod {
  start_date: string;
  end_date: string;
  part: LeavePart;
  days: LeaveDay[];
  total_hours: number;
  paid_hours: number;
  unpaid_hours: number;
}

export interface LeaveFigures extends LeavePeriod {
  balances: BalanceChange[]; // empty for a type without a yearly balance
  weeks: { week_start: string; available_hours: number; planned_hours: number | null; short_hours: number }[];
  warnings: { code: string; message: string }[];
}

export interface LeavePreview extends LeaveFigures {
  approver_name: string;
}

export interface LeaveApproval extends LeaveFigures {
  id: string;
  stage: "approval" | "signoff" | "cancellation"; // at cancellation, balances show what agreeing gives back
  user_id: string;
  user_name: string;
  type_name: string;
  submitted_at: string;
  reason: string | null; // private; null at sign-off
  paid_reason: string | null; // the approver's justification, at sign-off
  can_keep_paid: boolean;
  cancellation_reason: string | null; // private; "" when none was given, null at the other stages
}

export interface LeaveDecision {
  id: string;
  status: LeaveRequestStatus;
}

// The person's own request. Hours kept paid by an approved exception are in paid_hours.
export interface LeaveRequest extends LeavePeriod {
  id: string;
  type_id: string;
  type_name: string;
  status: LeaveRequestStatus;
  reason: string;
  approver_name: string;
  decision_reason: string;
  paid_exception: { hours: number; approved: boolean | null; signoff_reason: string } | null; // approved null = waiting
  // The latest one. Its approver_name is who decides it, which can be someone else than who approved the leave.
  // approved null = waiting, false = refused and the leave is still valid.
  cancellation: { reason: string; approved: boolean | null; decision_reason: string; approver_name: string; requested_at: string } | null;
  can_withdraw: boolean;
  submitted_at: string;
}

// HR's list: neither the type nor the reason.
export interface HrLeaveRequest {
  id: string;
  user_id: string;
  user_name: string;
  status: LeaveRequestStatus;
  start_date: string;
  end_date: string;
  total_hours: number;
  paid_hours: number;
  unpaid_hours: number;
  approver_name: string;
  approver_active: boolean; // false = nobody can decide it now
  submitted_at: string;
}

// What one sentence says about the leave: null where it says nothing, and at most one question.
export interface LeaveInterpretation {
  type_id: string | null;
  start_date: string | null;
  end_date: string | null;
  part: LeavePart | null;
  start_time: string | null;
  end_time: string | null;
  question: string | null;
}

// HR only: approved leave that a submitted timesheet does not show (timesheets/schemas.py).
export interface LeaveCorrectionNeeded {
  leave_request_id: string;
  user_id: string;
  user_name: string;
  weeks: { week_start: string; hours: number }[];
}

export interface LeaveCorrection {
  leave_request_id: string;
  action: "cancel" | "remove_days" | "return_sheets";
  returned_weeks: string[];
}

// ---------- Reports (reports/schemas.py) ----------

interface WorkTotals {
  approved_hours: number; // final approval given, overtime included
  approved_overtime_hours: number;
  submitted_hours: number; // not finally approved yet, overtime included
}

export interface CapacityHours extends WorkTotals {
  scheduled_hours: number;
  holiday_hours: number;
  leave_hours: number;
  available_hours: number;
  pending_leave_hours: number; // not subtracted
}

export interface CapacityRow extends CapacityHours {
  user_id: string;
  user_name: string;
  week_start: string;
}

export interface CapacityReport {
  work_scope: "all" | "own_projects";
  rows: CapacityRow[];
  totals: CapacityHours;
}

export interface PlannedActualRow extends WorkTotals {
  user_id: string;
  user_name: string;
  week_start: string;
  planned_hours: number | null; // null = not set
  difference_hours: number | null;
  variance_reason: string | null;
}

export interface PlannedActualReport {
  rows: PlannedActualRow[];
  totals: WorkTotals & {
    planned_hours: number | null;
    difference_hours: number | null;
    approved_without_plan_hours: number; // approved = planned + difference + this
  };
}

export interface UtilisationHours extends WorkTotals {
  available_hours: number;
  utilisation_percent: number | null; // null = not applicable
}

export interface UtilisationReport {
  formula: string;
  total: UtilisationHours;
  departments: (UtilisationHours & { department_code: DepartmentCode; department_name: string })[];
  projects: (UtilisationHours & { project_id: string | null; project_code: string; project_name: string })[]; // null = Internal
  work_types: (UtilisationHours & { type: string })[];
}

export interface ExportSummary {
  time_zone: string;
  row_count: number;
  work_hours: number; // overtime not included
  overtime_hours: number;
  leave_hours: number; // the three below together
  paid_leave_hours: number;
  unpaid_leave_hours: number;
  paid_exception_hours: number;
}

// ---------- Notifications (notifications/schemas.py) ----------

export interface Notification {
  id: string;
  event: string;
  ref_type: string;
  ref_id: string;
  message: string;
  link: string; // a tab name: projects | access_requests | timesheet | approvals | leave | planning
  read_at: string | null;
  created_at: string;
}
