import React, { useEffect, useState } from "react";
import {
  Briefcase,
  Building2,
  Clock,
  FileSpreadsheet,
  FolderKanban,
  Link2,
  ShieldCheck,
  Users,
} from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import type { NavTab } from "../../shared/components/Layout";
import {
  EMPLOYMENT_DEFAULTS,
  ROLE_LABELS,
  type DepartmentSummary,
  type Project,
  type ResourceAccessRequest,
} from "../../shared/types";
import { useAuth } from "../auth/AuthContext";

interface OverviewPageProps {
  onNavigate: (tab: NavTab) => void;
}

export const OverviewPage: React.FC<OverviewPageProps> = ({ onNavigate }) => {
  const { user } = useAuth();
  const [departments, setDepartments] = useState<DepartmentSummary[]>([]);
  const [myProjects, setMyProjects] = useState<Project[]>([]);
  const [myAccess, setMyAccess] = useState<ResourceAccessRequest[]>([]);

  useEffect(() => {
    apiRequest<DepartmentSummary[]>("/api/departments")
      .then(setDepartments)
      .catch(() => setDepartments([]));
    if (user && user.role === "employee") {
      apiRequest<Project[]>("/api/projects/my-assignments")
        .then(setMyProjects)
        .catch(() => setMyProjects([]));
      if (user.department_code !== "hr") {
        apiRequest<ResourceAccessRequest[]>("/api/projects/resource-requests")
          .then(setMyAccess)
          .catch(() => setMyAccess([]));
      }
    }
  }, [user]);

  if (!user) return null;
  const caps = user.capabilities;
  const empMeta = EMPLOYMENT_DEFAULTS[user.employment_type];

  const sectors = departments.filter((d) => d.kind === "sector");
  const internals = departments.filter((d) => d.kind === "internal");

  return (
    <div className="space-y-8">
      {/* Editorial Surge Hero Banner */}
      <div className="bg-white rounded-2xl border border-neutral-200/90 p-7 sm:p-8 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-6">
        <div className="flex items-start gap-4">
          <span className="w-1.5 self-stretch rounded-full bg-[#E91D27] shrink-0" />
          <div>
            <div className="flex flex-wrap items-center gap-2 mb-2">
              <span className="text-xs font-bold uppercase tracking-[0.14em] text-[#E91D27]">
                {user.department_name}
              </span>
              <span className="text-neutral-300">&bull;</span>
              <span className="text-xs font-semibold uppercase tracking-wider text-neutral-500">
                {ROLE_LABELS[user.role]}
              </span>
            </div>
            <h1 className="font-display text-2xl sm:text-3xl font-extrabold text-[#171717]">
              Welcome back, {user.full_name}
            </h1>
            <p className="text-sm text-neutral-500 mt-1.5 max-w-2xl">
              {user.job_title || "Surge Global Team Member"} &mdash;{" "}
              {user.manager_name
                ? `Reporting to ${user.manager_name} (${user.department_name} Manager)`
                : user.role === "leadership"
                ? "Executive Leadership (org directory, Jira project oversight & audit trail)"
                : `Department Manager for ${user.department_name}`}
            </p>
          </div>
        </div>

        {/* Contracted Capacity Pill Card */}
        <div className="flex items-center gap-4 rounded-2xl bg-[#F7F7F8] border border-neutral-200/80 px-5 py-4 shrink-0">
          <div>
            <div className="text-[11px] font-semibold uppercase tracking-wider text-neutral-500">
              Contracted Baseline
            </div>
            <div className="flex items-baseline gap-1.5 mt-0.5">
              <span className="font-display text-2xl font-extrabold text-[#171717] tabular-nums">
                {user.weekly_capacity_hours}h
              </span>
              <span className="text-xs text-neutral-500">/ week</span>
            </div>
            <div className="text-xs font-medium text-neutral-600 mt-0.5">
              {empMeta.label}
              {user.contract_end_date ? ` • Ends ${user.contract_end_date}` : ""}
            </div>
          </div>
        </div>
      </div>

      {/* Active Part 1 Portals & Modular Monolith Roadmap */}
      <div>
        <div className="flex items-center justify-between mb-4">
          <h2 className="font-display text-lg font-bold text-[#171717]">
            Your Workspace Modules
          </h2>
          <span className="text-xs font-medium text-neutral-500">
            Modular Monolith &bull; Part 1 Live
          </span>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
          {/* Active: User / Roster Portal */}
          {(caps.can_view_full_directory || user.role === "manager") && (
            <button
              type="button"
              onClick={() => onNavigate("users")}
              className="text-left bg-white rounded-2xl border border-neutral-200/90 hover:border-[#171717] p-6 transition group cursor-pointer"
            >
              <div className="flex items-center justify-between mb-4">
                <div className="w-10 h-10 rounded-xl bg-[#171717] text-white flex items-center justify-center group-hover:bg-[#E91D27] transition-colors">
                  <Users className="w-5 h-5" />
                </div>
                <span className="text-[11px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-emerald-50 text-emerald-700">
                  Live • Part 1
                </span>
              </div>
              <h3 className="font-display text-base font-bold text-[#171717]">
                {caps.can_manage_users ? "User Management Portal" : `${user.department_name} Roster`}
              </h3>
              <p className="text-xs text-neutral-500 mt-1.5 leading-relaxed">
                {caps.can_run_security_ops
                  ? "Approve/reject HR Google SSO onboarding & termination requests, unlock accounts, revoke sessions & view Audit Logs (profile edits are HR-only)."
                  : caps.can_edit_users
                  ? "Edit employee details & contracts (source of truth) and send onboarding/termination requests to IT for execution."
                  : "Review your department team, contracted weekly hours, and reporting lines."}
              </p>
            </button>
          )}

          {/* Active: Projects & Leadership Governance */}
          {caps.can_view_projects && (
            <button
              type="button"
              onClick={() => onNavigate("projects")}
              className="text-left bg-white rounded-2xl border border-neutral-200/90 hover:border-[#171717] p-6 transition group cursor-pointer"
            >
              <div className="flex items-center justify-between mb-4">
                <div className="w-10 h-10 rounded-xl bg-[#171717] text-white flex items-center justify-center group-hover:bg-[#E91D27] transition-colors">
                  <FolderKanban className="w-5 h-5" />
                </div>
                <span className="text-[11px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-emerald-50 text-emerald-700">
                  Live • Part 1
                </span>
              </div>
              <h3 className="font-display text-base font-bold text-[#171717]">
                {user.role === "leadership"
                  ? "Jira Projects Portfolio"
                  : caps.can_import_jira_projects
                  ? "Jira Projects & Team Staffing"
                  : "My Assigned Projects"}
              </h3>
              <p className="text-xs text-neutral-500 mt-1.5 leading-relaxed">
                {user.role === "leadership"
                  ? "Review active Jira-synced projects, sector PM ownership, and staffing across all four client sectors."
                  : caps.can_import_jira_projects
                  ? "Import projects directly from Surge's connected Jira site, link GitHub repos, assign a PM, and staff your sector team."
                  : "View Jira-synced projects assigned to you and request worktool resource access for your team."}
              </p>
            </button>
          )}

          {/* Active: IT Worktools & Resource Access */}
          {caps.can_manage_integrations && (
            <button
              type="button"
              onClick={() => onNavigate("worktools")}
              className="text-left bg-white rounded-2xl border border-neutral-200/90 hover:border-[#171717] p-6 transition group cursor-pointer"
            >
              <div className="flex items-center justify-between mb-4">
                <div className="w-10 h-10 rounded-xl bg-[#171717] text-white flex items-center justify-center group-hover:bg-[#E91D27] transition-colors">
                  <Link2 className="w-5 h-5" />
                </div>
                <span className="text-[11px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-emerald-50 text-emerald-700">
                  Live • IT Only
                </span>
              </div>
              <h3 className="font-display text-base font-bold text-[#171717]">
                Company Worktools &amp; Access
              </h3>
              <p className="text-xs text-neutral-500 mt-1.5 leading-relaxed">
                Connect Surge&apos;s Jira Cloud site, GitHub organization, Google Calendar &amp; Outlook Calendar and grant PM resource access requests.
              </p>
            </button>
          )}

          {/* Active: Security Audit Logs */}
          {caps.can_view_audit_logs && (
            <button
              type="button"
              onClick={() => onNavigate("audit_logs")}
              className="text-left bg-white rounded-2xl border border-neutral-200/90 hover:border-[#171717] p-6 transition group cursor-pointer"
            >
              <div className="flex items-center justify-between mb-4">
                <div className="w-10 h-10 rounded-xl bg-[#171717] text-white flex items-center justify-center group-hover:bg-[#E91D27] transition-colors">
                  <ShieldCheck className="w-5 h-5" />
                </div>
                <span className="text-[11px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-emerald-50 text-emerald-700">
                  Live • Part 1
                </span>
              </div>
              <h3 className="font-display text-base font-bold text-[#171717]">
                Security &amp; Audit Trail
              </h3>
              <p className="text-xs text-neutral-500 mt-1.5 leading-relaxed">
                Inspect login events, token replay alerts, lockouts, RBAC denials, and user changes.
              </p>
            </button>
          )}

          {/* Active: Personal Account & Privacy */}
          <button
            type="button"
            onClick={() => onNavigate("account")}
            className="text-left bg-white rounded-2xl border border-neutral-200/90 hover:border-[#171717] p-6 transition group cursor-pointer"
          >
            <div className="flex items-center justify-between mb-4">
              <div className="w-10 h-10 rounded-xl bg-[#171717] text-white flex items-center justify-center group-hover:bg-[#E91D27] transition-colors">
                <Briefcase className="w-5 h-5" />
              </div>
              <span className="text-[11px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-emerald-50 text-emerald-700">
                Live • Part 1
              </span>
            </div>
            <h3 className="font-display text-base font-bold text-[#171717]">
              Account, Privacy &amp; Sessions
            </h3>
            <p className="text-xs text-neutral-500 mt-1.5 leading-relaxed">
              Configure timesheet suggestion opt-in, review your Google SSO status, and manage active devices.
            </p>
          </button>

          {/* Active Module: Pre-filled Timesheets */}
          <button
            type="button"
            onClick={() => onNavigate("timesheets")}
            className="text-left bg-white rounded-2xl border border-neutral-200/90 hover:border-[#171717] p-6 transition group cursor-pointer"
          >
            <div className="flex items-center justify-between mb-4">
              <div className="w-10 h-10 rounded-xl bg-[#171717] text-white flex items-center justify-center group-hover:bg-[#E91D27] transition-colors">
                <Clock className="w-5 h-5" />
              </div>
              <span className="text-[11px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-emerald-50 text-emerald-700">
                Live
              </span>
            </div>
            <h3 className="font-display text-base font-bold text-[#171717]">
              {caps.can_approve_timesheets ? "Timesheets & Approvals" : "Pre-filled Timesheets"}
            </h3>
            <p className="text-xs text-neutral-500 mt-1.5 leading-relaxed">
              {caps.can_approve_timesheets
                ? "Review grouped weekly entries, submit your timesheet, and approve incoming team slices."
                : "Review suggested entries from Jira, GitHub & Surge Calendar, edit hours, and submit for approval."}
            </p>
          </button>

          {/* Upcoming Module: HR Payroll CSV (Part 2 — HR Only) */}
          {caps.can_export_payroll && (
            <div className="bg-white/70 rounded-2xl border border-dashed border-neutral-300 p-6">
              <div className="flex items-center justify-between mb-4">
                <div className="w-10 h-10 rounded-xl bg-neutral-100 text-neutral-500 flex items-center justify-center">
                  <FileSpreadsheet className="w-5 h-5" />
                </div>
                <span className="text-[11px] font-semibold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-neutral-100 text-neutral-500">
                  Next • Part 2
                </span>
              </div>
              <h3 className="font-display text-base font-bold text-neutral-700">
                HR Payroll CSV Export
              </h3>
              <p className="text-xs text-neutral-500 mt-1.5 leading-relaxed">
                Generate payroll-ready `.csv` exports from approved employee timesheets for Surge&apos;s payroll software.
              </p>
            </div>
          )}
        </div>
      </div>

      {/* Assigned Projects & Granted Worktool Access (Base Employees) */}
      {user.role === "employee" && myProjects.length > 0 && (
        <div className="bg-white rounded-2xl border border-neutral-200/90 p-6 space-y-4">
          <div className="flex items-center gap-2">
            <FolderKanban className="w-4 h-4 text-[#E91D27]" />
            <h2 className="font-display text-base font-bold text-[#171717]">
              My Assigned Projects &amp; Worktool Access
            </h2>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3.5">
            {myProjects.map((proj) => {
              const projAccess = myAccess.filter((a) => a.project_id === proj.id);
              return (
                <div key={proj.id} className="rounded-xl border border-neutral-200/80 p-4 space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono text-xs font-bold px-2 py-0.5 rounded bg-neutral-100 text-[#171717]">
                      {proj.code}
                    </span>
                    <span className="text-[11px] font-semibold text-neutral-500">
                      PM: {proj.project_manager_name}
                    </span>
                  </div>
                  <div className="font-display text-sm font-bold text-[#171717]">{proj.name}</div>
                  {projAccess.length > 0 && (
                    <div className="flex flex-wrap gap-1.5 pt-1">
                      {projAccess.map((a) => (
                        <span
                          key={a.id}
                          className={`text-[10px] font-semibold px-2 py-0.5 rounded-full ${
                            a.status === "granted"
                              ? "bg-emerald-50 text-emerald-700"
                              : a.status === "pending"
                              ? "bg-amber-100 text-amber-800"
                              : "bg-neutral-100 text-neutral-500"
                          }`}
                        >
                          {a.provider}: {a.resource_identifier} ({a.status})
                        </span>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Surge Organizational Units Snapshot */}
      {departments.length > 0 && (
        <div className="space-y-4">
          <div className="flex items-center gap-2">
            <Building2 className="w-4 h-4 text-[#E91D27]" />
            <h2 className="font-display text-lg font-bold text-[#171717]">
              Surge Organizational Structure
            </h2>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-3.5">
            {[...sectors, ...internals].map((dept) => (
              <div
                key={dept.id}
                className="bg-white rounded-2xl border border-neutral-200/90 p-5 flex flex-col justify-between"
              >
                <div>
                  <div className="flex items-center justify-between gap-2 mb-2">
                    <span
                      className={`text-[10px] font-bold uppercase tracking-wider px-2 py-0.5 rounded-full ${
                        dept.kind === "sector"
                          ? "bg-[#E91D27]/10 text-[#E91D27]"
                          : "bg-neutral-100 text-neutral-600"
                      }`}
                    >
                      {dept.kind === "sector" ? "Client Sector" : "Internal Dept"}
                    </span>
                    <span className="text-xs font-semibold text-neutral-500 tabular-nums">
                      {dept.total_contracted_hours}h/wk
                    </span>
                  </div>
                  <h3 className="font-display text-base font-bold text-[#171717]">
                    {dept.name}
                  </h3>
                  <p className="text-xs text-neutral-500 mt-1">
                    {dept.has_manager
                      ? `Manager: ${dept.manager_name ?? "Unassigned"}`
                      : "Executive level (no dept manager)"}
                  </p>
                </div>

                <div className="mt-4 pt-3 border-t border-neutral-100 flex items-center justify-between text-xs text-neutral-500">
                  <span className="tabular-nums">
                    {dept.active_employee_count}{" "}
                    {dept.has_manager ? "employee(s)" : "executive(s)"}
                  </span>
                  {dept.active_pm_count > 0 && (
                    <span className="font-semibold text-[#E91D27] tabular-nums">
                      {dept.active_pm_count} PM(s)
                    </span>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
