import React, { useEffect, useState } from "react";
import {
  ArrowUpRight,
  Award,
  Briefcase,
  Building2,
  CalendarClock,
  Clock,
  FileSpreadsheet,
  FolderKanban,
  ShieldCheck,
  Users,
} from "lucide-react";
import { apiRequest } from "../../shared/api/client";
import type { NavTab } from "../../shared/components/Layout";
import { EMPLOYMENT_DEFAULTS, type DepartmentSummary } from "../../shared/types";
import { useAuth } from "../auth/AuthContext";

interface OverviewPageProps {
  onNavigate: (tab: NavTab) => void;
}

export const OverviewPage: React.FC<OverviewPageProps> = ({ onNavigate }) => {
  const { user } = useAuth();
  const [departments, setDepartments] = useState<DepartmentSummary[]>([]);

  useEffect(() => {
    apiRequest<DepartmentSummary[]>("/api/departments")
      .then(setDepartments)
      .catch(() => setDepartments([]));
  }, []);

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
                {user.role}
              </span>
              {caps.is_project_manager && (
                <span className="inline-flex items-center gap-1 rounded-full bg-[#E91D27]/10 text-[#E91D27] text-[11px] font-bold px-2.5 py-0.5">
                  <Award className="w-3 h-3" />
                  Elevated Project Manager
                </span>
              )}
            </div>
            <h1 className="font-display text-2xl sm:text-3xl font-extrabold text-[#171717]">
              Welcome back, {user.full_name}
            </h1>
            <p className="text-sm text-neutral-500 mt-1.5 max-w-2xl">
              {user.job_title || "Surge Global Team Member"} &mdash;{" "}
              {user.manager_name
                ? `Reporting to ${user.manager_name} (${user.department_name} Manager)`
                : user.role === "leadership"
                ? "Executive Leadership (organization-wide read-only visibility)"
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

      {/* Active PM Scope Callout (if employee holds active PM elevation) */}
      {user.active_pm_elevations.length > 0 && (
        <div className="rounded-2xl bg-[#171717] text-white p-6 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div className="flex items-start gap-3.5">
            <div className="w-10 h-10 rounded-xl bg-[#E91D27] flex items-center justify-center shrink-0">
              <Award className="w-5 h-5 text-white" />
            </div>
            <div>
              <h2 className="font-display text-base font-bold">
                Active Project Manager Elevation
              </h2>
              <p className="text-xs text-white/70 mt-0.5">
                Granted by your Department Manager ({user.manager_name}). You retain your reporting
                line while holding elevated project controls for:
              </p>
              <div className="flex flex-wrap gap-2 mt-3">
                {user.active_pm_elevations.map((el) => (
                  <span
                    key={el.id}
                    className="inline-flex items-center gap-1.5 rounded-full bg-white/10 border border-white/15 px-3 py-1 text-xs font-semibold"
                  >
                    <span className="text-[#E91D27]">{el.project_scope_code}</span>
                    <span>{el.project_scope_name}</span>
                  </span>
                ))}
              </div>
            </div>
          </div>
          <button
            type="button"
            onClick={() => onNavigate("pm_elevations")}
            className="shrink-0 inline-flex items-center gap-1.5 rounded-full bg-white text-[#171717] hover:bg-[#E91D27] hover:text-white text-xs font-bold px-4 py-2 transition cursor-pointer"
          >
            View PM Scopes
            <ArrowUpRight className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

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
                  ? "Approve/reject HR onboarding & deactivation requests, unlock accounts, reset passwords & revoke sessions (profile edits are HR-only)."
                  : caps.can_edit_users
                  ? "Edit employee details & contracts (source of truth) and send onboarding/deactivation requests to IT for execution."
                  : "Review your department team, contracted capacity baselines, and reporting lines."}
              </p>
            </button>
          )}

          {/* Active: PM Elevations (Sector Managers & Elevated PMs only) */}
          {(caps.can_grant_pm_elevation || caps.is_project_manager) && (
            <button
              type="button"
              onClick={() => onNavigate("pm_elevations")}
              className="text-left bg-white rounded-2xl border border-neutral-200/90 hover:border-[#171717] p-6 transition group cursor-pointer"
            >
              <div className="flex items-center justify-between mb-4">
                <div className="w-10 h-10 rounded-xl bg-[#171717] text-white flex items-center justify-center group-hover:bg-[#E91D27] transition-colors">
                  <Award className="w-5 h-5" />
                </div>
                <span className="text-[11px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-emerald-50 text-emerald-700">
                  Live • Part 1
                </span>
              </div>
              <h3 className="font-display text-base font-bold text-[#171717]">
                Project Manager Elevations
              </h3>
              <p className="text-xs text-neutral-500 mt-1.5 leading-relaxed">
                {caps.can_grant_pm_elevation
                  ? `Elevate or revoke employees inside ${user.department_name} for project-scoped PM controls.`
                  : "Inspect active manager-granted Project Manager elevations across departments."}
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
              Configure timesheet suggestion opt-in, manage active devices, and update your password.
            </p>
          </button>

          {/* Upcoming Module: Prefilled Timesheets (Part 2) */}
          {user.role !== "leadership" && (
            <div className="bg-white/70 rounded-2xl border border-dashed border-neutral-300 p-6">
              <div className="flex items-center justify-between mb-4">
                <div className="w-10 h-10 rounded-xl bg-neutral-100 text-neutral-500 flex items-center justify-center">
                  <Clock className="w-5 h-5" />
                </div>
                <span className="text-[11px] font-semibold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-neutral-100 text-neutral-500">
                  Next • Part 2
                </span>
              </div>
              <h3 className="font-display text-base font-bold text-neutral-700">
                Pre-filled Timesheets
              </h3>
              <p className="text-xs text-neutral-500 mt-1.5 leading-relaxed">
                Live Google Calendar, GitHub &amp; Jira activity grouping, review/edit, validation loop &amp; submission.
              </p>
            </div>
          )}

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

          {/* Upcoming Module: Strictly Scoped Capacity (Part 3 — Dept Manager & PM ONLY, hidden from HR) */}
          {caps.can_view_team_capacity && (
            <div className="bg-white/70 rounded-2xl border border-dashed border-neutral-300 p-6">
              <div className="flex items-center justify-between mb-4">
                <div className="w-10 h-10 rounded-xl bg-neutral-100 text-neutral-500 flex items-center justify-center">
                  <CalendarClock className="w-5 h-5" />
                </div>
                <span className="text-[11px] font-semibold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-neutral-100 text-neutral-500">
                  Part 3
                </span>
              </div>
              <h3 className="font-display text-base font-bold text-neutral-700">
                Check Capacity &amp; Assign Work
              </h3>
              <p className="text-xs text-neutral-500 mt-1.5 leading-relaxed">
                Strictly scoped to your department/project team: contracted hours check, overcapacity flags &amp; time-sensitive overlap resolution.
              </p>
            </div>
          )}

          {/* Upcoming Module: Estimated vs Actual Effort (Part 4 — Sector Managers & Elevated PMs ONLY) */}
          {(caps.is_project_manager || caps.can_grant_pm_elevation) && (
            <div className="bg-white/70 rounded-2xl border border-dashed border-neutral-300 p-6">
              <div className="flex items-center justify-between mb-4">
                <div className="w-10 h-10 rounded-xl bg-neutral-100 text-neutral-500 flex items-center justify-center">
                  <FolderKanban className="w-5 h-5" />
                </div>
                <span className="text-[11px] font-semibold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-neutral-100 text-neutral-500">
                  Part 4
                </span>
              </div>
              <h3 className="font-display text-base font-bold text-neutral-700">
                Estimated vs. Actual Effort
              </h3>
              <p className="text-xs text-neutral-500 mt-1.5 leading-relaxed">
                Assign subtask estimates, two-way sync with Jira/Git, flag overruns &amp; push revised estimates.
              </p>
            </div>
          )}
        </div>
      </div>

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
                      {dept.active_pm_count} Active PM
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
