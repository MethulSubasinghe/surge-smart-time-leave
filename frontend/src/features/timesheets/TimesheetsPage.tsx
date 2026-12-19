import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Calendar,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Clock,
  Edit3,
  ExternalLink,
  FolderKanban,
  GitBranch,
  Inbox,
  Plus,
  RefreshCw,
  Send,
  ShieldAlert,
  Sparkles,
  Trash2,
  X,
  XCircle,
} from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import type {
  ActivityEvidenceItem,
  ApprovalSliceDetail,
  ApprovalSliceSummary,
  EntrySource,
  PrivacySettings,
  SliceStatus,
  Timesheet,
  TimesheetEntry,
  TimesheetPolicy,
  TimesheetStatus,
} from "../../shared/types";
import { useAuth } from "../auth/AuthContext";

type SubTab = "my_timesheet" | "approvals";

function getMondayISO(baseDate: Date): string {
  const d = new Date(baseDate);
  const day = d.getDay();
  const diff = day === 0 ? -6 : 1 - day;
  d.setDate(d.getDate() + diff);
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${dd}`;
}

function shiftWeekISO(weekStartISO: string, deltaWeeks: number): string {
  const [y, m, d] = weekStartISO.split("-").map(Number);
  const dt = new Date(y, m - 1, d + deltaWeeks * 7);
  return getMondayISO(dt);
}

const SOURCE_META: Record<EntrySource, { label: string; className: string }> = {
  jira_github: {
    label: "Jira + GitHub",
    className: "bg-indigo-50 text-indigo-700 border border-indigo-200/80",
  },
  jira: {
    label: "Jira",
    className: "bg-blue-50 text-blue-700 border border-blue-200/80",
  },
  github: {
    label: "GitHub",
    className: "bg-neutral-100 text-neutral-700 border border-neutral-200",
  },
  google_calendar: {
    label: "Surge Calendar",
    className: "bg-emerald-50 text-emerald-700 border border-emerald-200/80",
  },
  surge_portal: {
    label: "Surge Portal",
    className: "bg-rose-50 text-[#E91D27] border border-rose-200/80",
  },
  manual: {
    label: "Manual",
    className: "bg-amber-50 text-amber-800 border border-amber-200/80",
  },
};

const TIMESHEET_STATUS_META: Record<TimesheetStatus, { label: string; className: string }> = {
  draft: { label: "Draft", className: "bg-neutral-100 text-neutral-700" },
  submitted: { label: "Pending Approval", className: "bg-amber-100 text-amber-900" },
  partially_approved: { label: "Partially Approved", className: "bg-blue-50 text-blue-700" },
  approved: { label: "Approved", className: "bg-emerald-50 text-emerald-700" },
  changes_requested: { label: "Changes Requested", className: "bg-red-100 text-red-700" },
};

function formatMinutesLabel(hours: number): string {
  if (hours <= 0.01) return "< 1m";
  const totalMins = Math.round(hours * 60);
  if (totalMins < 60) return `${totalMins}m`;
  const h = Math.floor(totalMins / 60);
  const m = totalMins % 60;
  return m > 0 ? `${h}h ${m}m` : `${h}h`;
}

function formatSecondsCompact(seconds: number): string {
  if (seconds < 60) return seconds <= 1 ? "< 1m" : `${seconds}s`;
  const mins = Math.round(seconds / 60);
  if (mins < 60) return `${mins}m`;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return m > 0 ? `${h}h ${m}m` : `${h}h`;
}

interface EvidenceSessionGroup {
  sessionIndex: number;
  startedAt: string;
  endedAt: string;
  durationSeconds: number;
  items: ActivityEvidenceItem[];
}

function groupEvidenceIntoSessions(items: ActivityEvidenceItem[]): EvidenceSessionGroup[] {
  const byIdx = new Map<number, ActivityEvidenceItem[]>();
  for (const item of items) {
    const idx = item.session_index ?? 1;
    const arr = byIdx.get(idx) ?? [];
    arr.push(item);
    byIdx.set(idx, arr);
  }
  const sortedKeys = Array.from(byIdx.keys()).sort((a, b) => a - b);
  const result: EvidenceSessionGroup[] = [];
  for (const idx of sortedKeys) {
    const list = byIdx.get(idx)!;
    const first = list[0];
    const startedAt = first.session_started_at || first.started_at;
    const endedAt =
      first.session_ended_at ||
      list[list.length - 1].ended_at ||
      list[list.length - 1].started_at;
    const startMs = new Date(startedAt).getTime();
    const endMs = new Date(endedAt).getTime();
    const durationSeconds =
      typeof first.session_duration_seconds === "number"
        ? first.session_duration_seconds
        : Math.max(0, Math.round((endMs - startMs) / 1000));
    result.push({
      sessionIndex: idx,
      startedAt,
      endedAt,
      durationSeconds,
      items: list,
    });
  }
  return result;
}

const EVIDENCE_KIND_LABELS: Record<string, string> = {
  worklog: "Jira Worklog",
  changelog: "Jira Update",
  issue_update: "Jira Issue",
  commit: "GitHub Commit",
  pull_request: "GitHub Pull Request",
  calendar_event: "Surge Calendar Event",
  "account_request.onboarding_submitted": "Onboarding Request",
  "account_request.deactivation_submitted": "Termination Request",
  "account_request.reactivation_submitted": "Reactivation Request",
  "account_request.cancelled": "Request Cancelled",
  "account_request.rejected": "Request Rejected",
  "user.created": "Account Created",
  "user.updated": "Profile Updated",
  "user.deactivated": "Account Terminated",
  "user.activated": "Account Reactivated",
  "user.unlocked": "Account Unlocked",
  "user.org_worktools_linked": "Worktools Linked",
  "user.sessions_force_revoked": "Sessions Revoked",
  "integrations.org_connected": "Worktool Connected",
  "integrations.org_disconnected": "Worktool Disconnected",
  "integrations.org_tested": "Worktool Tested",
  "project.resource_access_granted": "Access Granted",
  "project.resource_access_revoked": "Access Revoked",
  "project.resource_access_rejected": "Access Rejected",
  "project.imported_from_jira": "Jira Project Imported",
  "project.synced_from_jira": "Jira Project Synced",
  "project.auto_synced_from_jira": "Jira Auto-Synced",
  "project.github_repo_linked": "GitHub Repo Linked",
};

const PROVIDER_OPEN_LABELS: Record<string, string> = {
  jira: "Open in Jira",
  github: "Open in GitHub",
  google_calendar: "Open in Google Calendar",
};

const SLICE_STATUS_META: Record<SliceStatus, { label: string; className: string }> = {
  pending: { label: "Pending Approval", className: "bg-amber-100 text-amber-900" },
  approved: { label: "Approved", className: "bg-emerald-50 text-emerald-700" },
  rejected: { label: "Rejected", className: "bg-red-100 text-red-700" },
};

export const TimesheetsPage: React.FC = () => {
  const { user, refreshUser } = useAuth();
  const canApprove = Boolean(user?.capabilities.can_approve_timesheets);
  const canManageSubmissionPolicy = Boolean(
    user?.capabilities.can_manage_integrations || user?.role === "leadership"
  );

  const [subTab, setSubTab] = useState<SubTab>("my_timesheet");
  const [weekStart, setWeekStart] = useState<string>(() => getMondayISO(new Date()));
  const [timesheet, setTimesheet] = useState<Timesheet | null>(null);
  const [approvals, setApprovals] = useState<ApprovalSliceDetail[]>([]);
  const [approvalStatusFilter, setApprovalStatusFilter] = useState<string>("pending");

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [refreshingSuggestions, setRefreshingSuggestions] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Validation error highlighting (`highlightInvalidEntries`)
  const [generalValidationErrors, setGeneralValidationErrors] = useState<string[]>([]);
  const [entryErrors, setEntryErrors] = useState<Record<string, string[]>>({});
  const [expandedEvidence, setExpandedEvidence] = useState<Record<string, boolean>>({});

  // Add / Edit Entry modal
  const [entryModalOpen, setEntryModalOpen] = useState(false);
  const [editingEntry, setEditingEntry] = useState<TimesheetEntry | null>(null);
  const [entryForm, setEntryForm] = useState({
    entry_date: "",
    project_id: "",
    task_key: "",
    title: "",
    hours: "1",
    notes: "",
  });

  // Approval Reject modal
  const [rejectTarget, setRejectTarget] = useState<ApprovalSliceDetail | null>(null);
  const [rejectNote, setRejectNote] = useState("");

  // Source Log Detail Tile modal
  const [selectedEvidence, setSelectedEvidence] = useState<{
    entryTitle: string;
    projectLabel: string;
    item: ActivityEvidenceItem;
  } | null>(null);

  const loadTimesheet = useCallback(async () => {
    setLoading(true);
    setError(null);
    setGeneralValidationErrors([]);
    setEntryErrors({});
    try {
      const data = await apiRequest<Timesheet>(`/api/timesheets/my?week_start=${weekStart}`);
      setTimesheet(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to load timesheet.");
    } finally {
      setLoading(false);
    }
  }, [weekStart]);

  const loadApprovals = useCallback(async () => {
    if (!canApprove) return;
    try {
      const qs = approvalStatusFilter ? `?status=${approvalStatusFilter}` : "";
      const list = await apiRequest<ApprovalSliceDetail[]>(`/api/timesheets/approvals${qs}`);
      setApprovals(list);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to load approval queue.");
    }
  }, [canApprove, approvalStatusFilter]);

  useEffect(() => {
    void loadTimesheet();
  }, [loadTimesheet]);

  useEffect(() => {
    void loadApprovals();
  }, [loadApprovals]);

  const groupedEntries = useMemo(() => {
    if (!timesheet) return [];
    const groups = new Map<
      string,
      {
        key: string;
        projectId: string | null;
        code: string;
        name: string;
        isInternal: boolean;
        approverLabel: string;
        slice: ApprovalSliceSummary | null;
        entries: TimesheetEntry[];
        subtotal: number;
      }
    >();

    const projById = new Map(timesheet.available_projects.map((p) => [p.id, p]));
    const sliceByProj = new Map<string, ApprovalSliceSummary>();
    for (const sl of timesheet.slices) {
      sliceByProj.set(sl.project_id ?? "__internal__", sl);
    }

    for (const entry of timesheet.entries) {
      const gKey = entry.project_id ?? "__internal__";
      if (!groups.has(gKey)) {
        const proj = entry.project_id ? projById.get(entry.project_id) : undefined;
        const sl =
          sliceByProj.get(gKey) ??
          (timesheet.slices.length === 1 &&
          (timesheet.slices[0].scope_type === "leadership_review" ||
            timesheet.slices[0].scope_type === "manager_review")
            ? timesheet.slices[0]
            : null);

        groups.set(gKey, {
          key: gKey,
          projectId: entry.project_id ?? null,
          code: entry.project_code || proj?.code || "",
          name: entry.project_id
            ? entry.project_name || proj?.name || "Project"
            : "Internal / Non-Project",
          isInternal: !entry.project_id,
          approverLabel: entry.project_id
            ? proj?.pm_detected
              ? `PM: ${proj.project_manager_name}`
              : sl?.approver_name || "Sector Manager"
            : user?.role === "manager"
            ? "Leadership"
            : user?.manager_name
            ? `Manager: ${user.manager_name}`
            : "Department Manager",
          slice: sl,
          entries: [],
          subtotal: 0,
        });
      }
      const grp = groups.get(gKey)!;
      grp.entries.push(entry);
      grp.subtotal = Math.round((grp.subtotal + entry.hours) * 100) / 100;
    }

    // Sort projects first, Internal section last
    return Array.from(groups.values()).sort((a, b) => {
      if (a.isInternal !== b.isInternal) return a.isInternal ? 1 : -1;
      return a.name.localeCompare(b.name);
    });
  }, [timesheet, user?.manager_name, user?.role]);

  if (!user) return null;

  const pendingApprovalsCount = approvals.filter((a) => a.status === "pending").length;

  const handleToggleSuggestions = async () => {
    if (!timesheet) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    const nextVal = !timesheet.suggestions_enabled;
    try {
      await apiRequest<PrivacySettings>("/api/auth/me/privacy", {
        method: "PUT",
        body: JSON.stringify({ timesheet_suggestions_enabled: nextVal }),
      });
      await refreshUser();
      const updated = await apiRequest<Timesheet>(
        `/api/timesheets/${timesheet.id}/refresh-suggestions`,
        { method: "POST" }
      );
      setTimesheet(updated);
      setNotice(
        nextVal ? "Timesheet suggestions enabled and refreshed." : "Timesheet suggestions turned off."
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to update suggestion setting.");
    } finally {
      setBusy(false);
    }
  };

  const handleToggleFridayPolicy = async () => {
    if (!timesheet) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    const nextVal = !timesheet.friday_only_submission;
    try {
      await apiRequest<TimesheetPolicy>("/api/timesheets/policy", {
        method: "PUT",
        body: JSON.stringify({ friday_only_submission: nextVal }),
      });
      await loadTimesheet();
      setNotice(
        nextVal
          ? "Submission window set to Fridays only."
          : "Submission window opened for any day."
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to update submission schedule.");
    } finally {
      setBusy(false);
    }
  };

  const handleRefreshSuggestions = async () => {
    if (!timesheet) return;
    setRefreshingSuggestions(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await apiRequest<Timesheet>(
        `/api/timesheets/${timesheet.id}/refresh-suggestions`,
        { method: "POST" }
      );
      setTimesheet(updated);
      setNotice("Synced latest Jira, GitHub & completed Surge Calendar suggestions.");
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to refresh suggestions.");
    } finally {
      setRefreshingSuggestions(false);
    }
  };

  const openAddEntryModal = (defaultProjectId = "") => {
    if (!timesheet) return;
    setEditingEntry(null);
    setEntryForm({
      entry_date: timesheet.week_start_date,
      project_id: defaultProjectId,
      task_key: "",
      title: "",
      hours: "1",
      notes: "",
    });
    setEntryModalOpen(true);
  };

  const openEditEntryModal = (entry: TimesheetEntry) => {
    setEditingEntry(entry);
    setEntryForm({
      entry_date: entry.entry_date,
      project_id: entry.project_id ?? "",
      task_key: entry.task_key,
      title: entry.title,
      hours: String(entry.hours),
      notes: entry.notes,
    });
    setEntryModalOpen(true);
  };

  const handleSaveEntry = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!timesheet) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const parsedHours = Number(entryForm.hours);
      if (editingEntry) {
        const updated = await apiRequest<Timesheet>(
          `/api/timesheets/${timesheet.id}/entries/${editingEntry.id}`,
          {
            method: "PATCH",
            body: JSON.stringify({
              entry_date: entryForm.entry_date,
              project_id: entryForm.project_id || null,
              clear_project: !entryForm.project_id,
              task_key: entryForm.task_key.trim(),
              title: entryForm.title.trim(),
              hours: parsedHours,
              notes: entryForm.notes.trim(),
            }),
          }
        );
        setTimesheet(updated);
        // Clear highlight on the fixed entry
        setEntryErrors((prev) => {
          const next = { ...prev };
          delete next[editingEntry.id];
          return next;
        });
      } else {
        const updated = await apiRequest<Timesheet>(`/api/timesheets/${timesheet.id}/entries`, {
          method: "POST",
          body: JSON.stringify({
            entry_date: entryForm.entry_date,
            project_id: entryForm.project_id || null,
            task_key: entryForm.task_key.trim(),
            title: entryForm.title.trim(),
            hours: parsedHours,
            notes: entryForm.notes.trim(),
          }),
        });
        setTimesheet(updated);
      }
      setEntryModalOpen(false);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to save entry.");
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteEntry = async (entry: TimesheetEntry) => {
    if (!timesheet) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await apiRequest<Timesheet>(
        `/api/timesheets/${timesheet.id}/entries/${entry.id}`,
        { method: "DELETE" }
      );
      setTimesheet(updated);
      setEntryErrors((prev) => {
        const next = { ...prev };
        delete next[entry.id];
        return next;
      });
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to delete entry.");
    } finally {
      setBusy(false);
    }
  };

  const handleSubmitTimesheet = async () => {
    if (!timesheet) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    setGeneralValidationErrors([]);
    setEntryErrors({});
    try {
      const submitted = await apiRequest<Timesheet>(`/api/timesheets/${timesheet.id}/submit`, {
        method: "POST",
      });
      setTimesheet(submitted);
      setNotice(
        `Timesheet submitted and routed across ${submitted.slices.length} approval section(s).`
      );
      if (canApprove) void loadApprovals();
    } catch (err) {
      if (err instanceof ApiError && err.status === 422 && err.payload) {
        const gErrs = Array.isArray(err.payload.general_errors)
          ? (err.payload.general_errors as string[])
          : [];
        const eErrs =
          err.payload.entry_errors && typeof err.payload.entry_errors === "object"
            ? (err.payload.entry_errors as Record<string, string[]>)
            : {};
        setGeneralValidationErrors(gErrs);
        setEntryErrors(eErrs);
        setError(err.detail);
      } else {
        setError(err instanceof ApiError ? err.detail : "Unable to submit timesheet.");
      }
    } finally {
      setBusy(false);
    }
  };

  const handleApproveSlice = async (slice: ApprovalSliceDetail) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<ApprovalSliceDetail>(`/api/timesheets/approvals/${slice.id}/decision`, {
        method: "POST",
        body: JSON.stringify({ decision: "approve", note: "Approved" }),
      });
      setNotice(`Approved ${slice.employee_name}'s ${slice.project_name} entries (${slice.total_hours}h).`);
      await loadApprovals();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to approve timesheet.");
    } finally {
      setBusy(false);
    }
  };

  const handleRejectSliceSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rejectTarget) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<ApprovalSliceDetail>(
        `/api/timesheets/approvals/${rejectTarget.id}/decision`,
        {
          method: "POST",
          body: JSON.stringify({ decision: "reject", note: rejectNote.trim() }),
        }
      );
      setNotice(`Returned ${rejectTarget.employee_name}'s ${rejectTarget.project_name} entries for edits.`);
      setRejectTarget(null);
      setRejectNote("");
      await loadApprovals();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to reject timesheet.");
    } finally {
      setBusy(false);
    }
  };

  const hasSubmittableEntries = Boolean(
    timesheet &&
      timesheet.entries.some((e) => !e.locked) &&
      timesheet.status !== "approved"
  );
  const canSubmitNow = Boolean(hasSubmittableEntries && timesheet?.can_submit_today);

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="bg-white rounded-2xl border border-neutral-200/90 p-6 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div className="flex items-start gap-3.5">
          <span className="w-1.5 self-stretch rounded-full bg-[#E91D27] shrink-0" />
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.14em] text-[#E91D27]">
              Time Tracking
            </p>
            <h1 className="font-display text-2xl font-extrabold text-[#171717] mt-0.5">
              {subTab === "my_timesheet" ? "Weekly Timesheet" : "Timesheet Approvals"}
            </h1>
            <p className="text-sm text-neutral-500 mt-1">
              {subTab === "my_timesheet"
                ? "Review grouped project & internal entries, edit hours, and submit for approval."
                : "Review and approve only the timesheet sections routed to you."}
            </p>
          </div>
        </div>

        {/* Sub-tabs for Approvers (PMs, Managers, Leadership) */}
        {canApprove && (
          <div className="inline-flex items-center rounded-full bg-[#F7F7F8] border border-neutral-200 p-1 self-start lg:self-center">
            <button
              type="button"
              onClick={() => setSubTab("my_timesheet")}
              className={`inline-flex items-center gap-2 rounded-full px-4 py-1.5 text-xs font-semibold transition cursor-pointer ${
                subTab === "my_timesheet"
                  ? "bg-[#171717] text-white"
                  : "text-neutral-600 hover:text-[#171717]"
              }`}
            >
              <Clock className="w-3.5 h-3.5" />
              My Timesheet
            </button>
            <button
              type="button"
              onClick={() => setSubTab("approvals")}
              className={`inline-flex items-center gap-2 rounded-full px-4 py-1.5 text-xs font-semibold transition cursor-pointer ${
                subTab === "approvals"
                  ? "bg-[#171717] text-white"
                  : "text-neutral-600 hover:text-[#171717]"
              }`}
            >
              <Inbox className="w-3.5 h-3.5" />
              Approvals Queue
              {pendingApprovalsCount > 0 && (
                <span className="rounded-full bg-[#E91D27] text-white text-[10px] font-bold px-2 py-0.5 tabular-nums">
                  {pendingApprovalsCount}
                </span>
              )}
            </button>
          </div>
        )}
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 space-y-1">
          <div className="flex items-center gap-2 font-semibold">
            <ShieldAlert className="w-4 h-4 shrink-0" />
            {error}
          </div>
          {generalValidationErrors.length > 0 && (
            <ul className="list-disc pl-6 text-xs space-y-0.5">
              {generalValidationErrors.map((g) => (
                <li key={g}>{g}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      {notice && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          {notice}
        </div>
      )}

      {/* ==================== MY TIMESHEET TAB ==================== */}
      {subTab === "my_timesheet" && (
        <>
          {/* Week Bar & Controls */}
          <div className="bg-white rounded-2xl border border-neutral-200/90 p-4 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => setWeekStart((w) => shiftWeekISO(w, -1))}
                className="p-2 rounded-full border border-neutral-200 hover:border-[#171717] text-neutral-600 cursor-pointer"
                title="Previous week"
              >
                <ChevronLeft className="w-4 h-4" />
              </button>
              <div className="px-3 py-1.5 rounded-full bg-[#F7F7F8] border border-neutral-200 text-xs font-semibold text-[#171717] tabular-nums inline-flex items-center gap-2">
                <Calendar className="w-3.5 h-3.5 text-[#E91D27]" />
                {timesheet
                  ? `${timesheet.week_start_date} — ${timesheet.week_end_date}`
                  : weekStart}
              </div>
              <button
                type="button"
                onClick={() => setWeekStart((w) => shiftWeekISO(w, 1))}
                className="p-2 rounded-full border border-neutral-200 hover:border-[#171717] text-neutral-600 cursor-pointer"
                title="Next week"
              >
                <ChevronRight className="w-4 h-4" />
              </button>
              <button
                type="button"
                onClick={() => setWeekStart(getMondayISO(new Date()))}
                className="px-3 py-1.5 rounded-full text-xs font-semibold text-neutral-600 hover:text-[#171717] hover:bg-neutral-100 cursor-pointer"
              >
                This Week
              </button>

              {timesheet && (
                <span
                  className={`ml-1 text-[11px] font-bold uppercase tracking-wider px-2.5 py-1 rounded-full ${
                    TIMESHEET_STATUS_META[timesheet.status].className
                  }`}
                >
                  {TIMESHEET_STATUS_META[timesheet.status].label}
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2.5">
              {timesheet && (
                <div className="px-3.5 py-1.5 rounded-full bg-[#F7F7F8] border border-neutral-200 text-xs tabular-nums">
                  <span className="font-extrabold text-[#171717]">{timesheet.total_hours}h</span>
                  <span className="text-neutral-500"> / {timesheet.weekly_capacity_hours}h</span>
                </div>
              )}

              {/* Suggestions On/Off Toggle */}
              {timesheet && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleToggleSuggestions()}
                  className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-semibold border transition cursor-pointer ${
                    timesheet.suggestions_enabled
                      ? "bg-[#E91D27]/10 border-[#E91D27]/30 text-[#E91D27]"
                      : "bg-neutral-100 border-neutral-200 text-neutral-600"
                  }`}
                >
                  <Sparkles className="w-3.5 h-3.5" />
                  Suggestions: {timesheet.suggestions_enabled ? "On" : "Off"}
                </button>
              )}

              {timesheet && timesheet.suggestions_enabled && timesheet.status !== "approved" && (
                <button
                  type="button"
                  disabled={refreshingSuggestions}
                  onClick={() => void handleRefreshSuggestions()}
                  className="inline-flex items-center gap-1.5 rounded-full border border-neutral-200 bg-white hover:border-[#171717] text-[#171717] text-xs font-semibold px-3.5 py-1.5 transition cursor-pointer disabled:opacity-50"
                >
                  <RefreshCw
                    className={`w-3.5 h-3.5 ${refreshingSuggestions ? "animate-spin" : ""}`}
                  />
                  Refresh
                </button>
              )}

              {timesheet && timesheet.status !== "approved" && timesheet.is_current_week && (
                <button
                  type="button"
                  onClick={() => openAddEntryModal()}
                  className="inline-flex items-center gap-1.5 rounded-full border border-neutral-200 bg-white hover:border-[#171717] text-[#171717] text-xs font-semibold px-3.5 py-1.5 transition cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5" />
                  Add Entry
                </button>
              )}

              {timesheet && canManageSubmissionPolicy && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleToggleFridayPolicy()}
                  className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-semibold border transition cursor-pointer ${
                    timesheet.friday_only_submission
                      ? "bg-neutral-100 border-neutral-200 text-neutral-700 hover:border-[#171717]"
                      : "bg-amber-50 border-amber-300 text-amber-900 hover:border-amber-500"
                  }`}
                  title="Toggle whether weekly timesheets require Friday submission"
                >
                  <Calendar className="w-3.5 h-3.5" />
                  {timesheet.friday_only_submission ? "Fridays Only" : "Any-Day Submit"}
                </button>
              )}

              {timesheet && (
                <button
                  type="button"
                  disabled={busy || !canSubmitNow}
                  title={
                    !timesheet.can_submit_today
                      ? timesheet.submission_blocked_reason || "Weekly timesheets can only be submitted on Fridays."
                      : undefined
                  }
                  onClick={() => void handleSubmitTimesheet()}
                  className="inline-flex items-center gap-1.5 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-4 py-2 transition cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                >
                  <Send className="w-3.5 h-3.5" />
                  {timesheet.status === "changes_requested" ? "Resubmit" : "Submit Timesheet"}
                </button>
              )}
            </div>
          </div>

          {timesheet && (!timesheet.can_submit_today || !timesheet.is_current_week) && timesheet.status !== "approved" && (
            <div className="rounded-xl border border-neutral-200 bg-[#FAFAFB] px-4 py-2.5 text-xs text-neutral-600 flex flex-wrap items-center gap-x-4 gap-y-1">
              {!timesheet.can_submit_today && (
                <span className="inline-flex items-center gap-1.5">
                  <Calendar className="w-3.5 h-3.5 text-[#E91D27]" />
                  {timesheet.submission_blocked_reason || "Weekly timesheets can only be submitted on Fridays."}
                </span>
              )}
              {!timesheet.is_current_week && (
                <span className="inline-flex items-center gap-1.5 text-neutral-500">
                  <Clock className="w-3.5 h-3.5" />
                  Manual entries can only be added to the current week&apos;s timesheet.
                </span>
              )}
            </div>
          )}

          {timesheet && timesheet.warnings.length > 0 && (
            <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-800 space-y-1">
              {timesheet.warnings.map((w) => (
                <div key={w} className="flex items-center gap-2">
                  <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                  {w}
                </div>
              ))}
            </div>
          )}

          {/* Approval Routing Summary Pills (when submitted) */}
          {timesheet && timesheet.slices.length > 0 && (
            <div className="bg-white rounded-2xl border border-neutral-200/90 p-4 flex flex-wrap items-center gap-2.5 text-xs">
              <span className="font-semibold text-[#171717]">Approval Routing:</span>
              {timesheet.slices.map((sl) => (
                <div
                  key={sl.id}
                  className="inline-flex items-center gap-2 rounded-full border border-neutral-200 bg-[#FAFAFB] px-3 py-1"
                >
                  <span className="font-semibold text-[#171717]">
                    {sl.project_code ? `${sl.project_code} (${sl.project_name})` : sl.project_name}
                  </span>
                  <span className="text-neutral-400">&rarr;</span>
                  <span className="text-neutral-600">{sl.approver_name}</span>
                  <span className="font-mono font-bold text-[#171717]">{sl.total_hours}h</span>
                  <span
                    className={`text-[10px] font-bold uppercase px-2 py-0.5 rounded-full ${
                      SLICE_STATUS_META[sl.status].className
                    }`}
                  >
                    {SLICE_STATUS_META[sl.status].label}
                  </span>
                </div>
              ))}
            </div>
          )}

          {/* Grouped Entries by Project + Internal */}
          {loading ? (
            <div className="bg-white rounded-2xl border border-neutral-200/90 p-12 text-center text-sm text-neutral-400">
              Loading weekly timesheet...
            </div>
          ) : groupedEntries.length === 0 ? (
            <div className="bg-white rounded-2xl border border-neutral-200/90 p-12 text-center space-y-3">
              <Clock className="w-8 h-8 text-neutral-300 mx-auto" />
              <p className="font-display text-base font-bold text-[#171717]">
                No entries for this week yet
              </p>
              <p className="text-xs text-neutral-500 max-w-md mx-auto">
                {timesheet?.suggestions_enabled
                  ? "No Jira, GitHub, or completed Surge Calendar activity was found for this week. Add entries manually or refresh once work is logged."
                  : "Suggestions are currently off. Click 'Add Entry' to log hours manually."}
              </p>
              {timesheet?.is_current_week && (
                <button
                  type="button"
                  onClick={() => openAddEntryModal()}
                  className="inline-flex items-center gap-1.5 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-4 py-2 transition cursor-pointer"
                >
                  <Plus className="w-3.5 h-3.5" />
                  Add Manual Entry
                </button>
              )}
            </div>
          ) : (
            <div className="space-y-4">
              {groupedEntries.map((group) => {
                const sliceStatus = group.slice?.status;
                const isGroupLocked = sliceStatus === "approved" || sliceStatus === "pending";
                return (
                  <div
                    key={group.key}
                    className="bg-white rounded-2xl border border-neutral-200/90 overflow-hidden"
                  >
                    {/* Group Header */}
                    <div className="px-5 py-3.5 bg-[#FAFAFB] border-b border-neutral-200/80 flex flex-wrap items-center justify-between gap-3">
                      <div className="flex flex-wrap items-center gap-2.5">
                        {group.isInternal ? (
                          <Clock className="w-4 h-4 text-neutral-500" />
                        ) : (
                          <FolderKanban className="w-4 h-4 text-[#E91D27]" />
                        )}
                        {group.code && (
                          <span className="font-mono text-[11px] font-bold px-2 py-0.5 rounded bg-[#171717] text-white">
                            {group.code}
                          </span>
                        )}
                        <h2 className="font-display text-sm font-bold text-[#171717]">
                          {group.name}
                        </h2>
                        <span className="text-xs text-neutral-500">
                          &bull; Approver: <strong className="text-neutral-700">{group.approverLabel}</strong>
                        </span>
                        {group.slice && (
                          <span
                            className={`text-[10px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full ${
                              SLICE_STATUS_META[group.slice.status].className
                            }`}
                          >
                            {SLICE_STATUS_META[group.slice.status].label}
                          </span>
                        )}
                      </div>

                      <div className="flex items-center gap-3">
                        <span className="font-display text-sm font-extrabold text-[#171717] tabular-nums">
                          {group.subtotal}h
                        </span>
                        {!isGroupLocked && timesheet?.status !== "approved" && timesheet?.is_current_week && (
                          <button
                            type="button"
                            onClick={() => openAddEntryModal(group.projectId ?? "")}
                            className="inline-flex items-center gap-1 text-xs font-semibold text-neutral-600 hover:text-[#E91D27] cursor-pointer"
                          >
                            <Plus className="w-3.5 h-3.5" />
                            Add
                          </button>
                        )}
                      </div>
                    </div>

                    {group.slice?.status === "rejected" && group.slice.decision_note && (
                      <div className="px-5 py-2.5 bg-red-50 border-b border-red-200 text-xs text-red-700 flex items-center gap-2">
                        <XCircle className="w-4 h-4 shrink-0" />
                        <span>
                          <strong>Returned by {group.slice.decided_by_name || group.slice.approver_name}:</strong>{" "}
                          {group.slice.decision_note}
                        </span>
                      </div>
                    )}

                    {/* Entries */}
                    <div className="divide-y divide-neutral-100">
                      {group.entries.map((entry) => {
                        const rowErrors = entryErrors[entry.id] || [];
                        const isInvalid = rowErrors.length > 0;
                        const srcMeta = SOURCE_META[entry.source] ?? SOURCE_META.manual;
                        const hasEvidence = entry.evidence_json && entry.evidence_json.length > 0;
                        const isExpanded = Boolean(expandedEvidence[entry.id]);

                        return (
                          <div
                            key={entry.id}
                            className={`px-5 py-3.5 transition ${
                              isInvalid ? "bg-red-50/70 ring-1 ring-inset ring-red-400" : "hover:bg-neutral-50/60"
                            }`}
                          >
                            <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                              <div className="space-y-1 min-w-0">
                                <div className="flex flex-wrap items-center gap-2">
                                  <span className="font-mono text-xs text-neutral-500 tabular-nums">
                                    {entry.entry_date}
                                  </span>
                                  <span
                                    className={`text-[10px] font-semibold px-2 py-0.5 rounded-full ${srcMeta.className}`}
                                  >
                                    {srcMeta.label}
                                  </span>
                                  {entry.is_suggested && !entry.user_edited && (
                                    <span className="text-[10px] font-medium text-neutral-400">
                                      Suggested
                                    </span>
                                  )}
                                  {entry.user_edited && entry.is_suggested && (
                                    <span className="text-[10px] font-medium text-neutral-500">
                                      Edited
                                    </span>
                                  )}
                                </div>

                                <div className="text-sm font-semibold text-[#171717]">
                                  {entry.title}
                                </div>

                                {entry.notes && (
                                  <div className="text-xs text-neutral-500">{entry.notes}</div>
                                )}

                                {hasEvidence && (() => {
                                  const sessCount = Math.max(
                                    1,
                                    ...entry.evidence_json.map((ev) => ev.session_count ?? 1)
                                  );
                                  return (
                                    <button
                                      type="button"
                                      onClick={() =>
                                        setExpandedEvidence((prev) => ({
                                          ...prev,
                                          [entry.id]: !prev[entry.id],
                                        }))
                                      }
                                      className="inline-flex items-center gap-1 text-[11px] font-semibold text-neutral-500 hover:text-[#171717] pt-0.5 cursor-pointer"
                                    >
                                      <GitBranch className="w-3 h-3" />
                                      {entry.evidence_json.length} grouped source log(s)
                                      {sessCount > 1 ? ` · ${sessCount} sessions` : ""}
                                      {isExpanded ? (
                                        <ChevronUp className="w-3 h-3" />
                                      ) : (
                                        <ChevronDown className="w-3 h-3" />
                                      )}
                                    </button>
                                  );
                                })()}

                                {isInvalid && (
                                  <div className="pt-1 space-y-0.5">
                                    {rowErrors.map((msg) => (
                                      <div
                                        key={msg}
                                        className="text-xs font-semibold text-red-700 flex items-center gap-1.5"
                                      >
                                        <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                                        {msg}
                                      </div>
                                    ))}
                                  </div>
                                )}
                              </div>

                              <div className="flex items-center gap-3 shrink-0 self-end sm:self-center">
                                <div className="text-right">
                                  <span className="font-display text-base font-extrabold text-[#171717] tabular-nums block leading-tight">
                                    {entry.hours}h
                                  </span>
                                  <span className="text-[10px] font-medium text-neutral-400 tabular-nums">
                                    {formatMinutesLabel(entry.hours)}
                                  </span>
                                </div>
                                {!entry.locked && (
                                  <div className="inline-flex items-center gap-1">
                                    <button
                                      type="button"
                                      onClick={() => openEditEntryModal(entry)}
                                      className="p-1.5 rounded-lg text-neutral-400 hover:text-[#171717] hover:bg-neutral-100 cursor-pointer"
                                      title="Edit entry"
                                    >
                                      <Edit3 className="w-4 h-4" />
                                    </button>
                                    <button
                                      type="button"
                                      disabled={busy}
                                      onClick={() => void handleDeleteEntry(entry)}
                                      className="p-1.5 rounded-lg text-neutral-400 hover:text-red-600 hover:bg-red-50 cursor-pointer"
                                      title="Remove entry"
                                    >
                                      <Trash2 className="w-4 h-4" />
                                    </button>
                                  </div>
                                )}
                              </div>
                            </div>

                            {/* Expanded Cross-Referenced Evidence Logs (grouped by 4-min work sessions) */}
                            {isExpanded && hasEvidence && (() => {
                              const sessions = groupEvidenceIntoSessions(entry.evidence_json);
                              const showSessionHeaders = sessions.length > 1;
                              return (
                                <div className="mt-3 rounded-xl bg-[#F7F7F8] border border-neutral-200/80 p-2.5 space-y-2.5 text-xs">
                                  {sessions.map((sess) => (
                                    <div key={`${entry.id}-sess-${sess.sessionIndex}`} className="space-y-1">
                                      {showSessionHeaders && (
                                        <div className="flex flex-wrap items-center gap-2 px-2 pt-1 pb-1 border-b border-neutral-200/80 text-[10px]">
                                          <span className="font-bold uppercase tracking-wider text-[#171717]">
                                            Session {sess.sessionIndex}
                                          </span>
                                          <span className="font-mono text-neutral-500 tabular-nums">
                                            {new Date(sess.startedAt).toLocaleTimeString([], {
                                              hour: "2-digit",
                                              minute: "2-digit",
                                            })}
                                            {" – "}
                                            {new Date(sess.endedAt).toLocaleTimeString([], {
                                              hour: "2-digit",
                                              minute: "2-digit",
                                            })}
                                          </span>
                                          <span className="px-1.5 py-0.5 rounded bg-white border border-neutral-200 font-semibold text-neutral-700 tabular-nums">
                                            {formatSecondsCompact(sess.durationSeconds)}
                                          </span>
                                        </div>
                                      )}
                                      {sess.items.map((ev, idx) => (
                                        <button
                                          key={`${entry.id}-s${sess.sessionIndex}-ev-${idx}`}
                                          type="button"
                                          onClick={() =>
                                            setSelectedEvidence({
                                              entryTitle: entry.title,
                                              projectLabel: group.code
                                                ? `${group.code} — ${group.name}`
                                                : group.name,
                                              item: ev,
                                            })
                                          }
                                          className="w-full text-left flex flex-wrap items-center justify-between gap-2 px-2.5 py-2 rounded-lg hover:bg-white hover:shadow-xs border border-transparent hover:border-neutral-200/90 transition text-[11px] cursor-pointer group"
                                        >
                                          <div className="flex items-center gap-2 min-w-0">
                                            <span className="uppercase font-bold text-neutral-500 shrink-0">
                                              {ev.provider.replace("_", " ")}
                                            </span>
                                            {ev.kind && EVIDENCE_KIND_LABELS[ev.kind] && (
                                              <span className="text-[10px] font-medium px-1.5 py-0.5 rounded bg-neutral-200/70 text-neutral-600 shrink-0">
                                                {EVIDENCE_KIND_LABELS[ev.kind]}
                                              </span>
                                            )}
                                            <span className="text-neutral-700 group-hover:text-[#171717] font-medium truncate">
                                              {ev.title}
                                            </span>
                                          </div>
                                          <div className="flex items-center gap-2 shrink-0">
                                            <span className="font-mono text-neutral-400 tabular-nums">
                                              {new Date(ev.started_at).toLocaleTimeString([], {
                                                hour: "2-digit",
                                                minute: "2-digit",
                                              })}
                                              {ev.ended_at
                                                ? ` – ${new Date(ev.ended_at).toLocaleTimeString([], {
                                                    hour: "2-digit",
                                                    minute: "2-digit",
                                                  })}`
                                                : ""}
                                            </span>
                                            <span className="text-[10px] font-semibold text-[#E91D27] opacity-80 group-hover:opacity-100">
                                              Details &rarr;
                                            </span>
                                          </div>
                                        </button>
                                      ))}
                                    </div>
                                  ))}
                                </div>
                              );
                            })()}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </>
      )}

      {/* ==================== APPROVALS QUEUE TAB (PMs, MANAGERS, LEADERSHIP) ==================== */}
      {subTab === "approvals" && canApprove && (
        <div className="space-y-4">
          <div className="flex items-center justify-between gap-3">
            <p className="text-xs text-neutral-500">
              Showing only sections routed to you ({approvals.length}).
            </p>
            <select
              value={approvalStatusFilter}
              onChange={(e) => setApprovalStatusFilter(e.target.value)}
              className="px-3.5 py-1.5 rounded-full border border-neutral-200 bg-white text-xs font-semibold"
            >
              <option value="pending">Pending Review</option>
              <option value="approved">Approved</option>
              <option value="rejected">Rejected</option>
              <option value="">All Statuses</option>
            </select>
          </div>

          {approvals.length === 0 ? (
            <div className="bg-white rounded-2xl border border-neutral-200/90 p-12 text-center text-sm text-neutral-400">
              No timesheet sections awaiting your review.
            </div>
          ) : (
            <div className="space-y-4">
              {approvals.map((sl) => (
                <div
                  key={sl.id}
                  className="bg-white rounded-2xl border border-neutral-200/90 overflow-hidden"
                >
                  <div className="p-5 border-b border-neutral-100 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        {sl.project_code && (
                          <span className="font-mono text-[11px] font-bold px-2 py-0.5 rounded bg-[#171717] text-white">
                            {sl.project_code}
                          </span>
                        )}
                        <span className="text-xs font-bold text-[#E91D27] uppercase tracking-wider">
                          {sl.project_name}
                        </span>
                        <span
                          className={`text-[10px] font-bold uppercase px-2.5 py-0.5 rounded-full ${
                            SLICE_STATUS_META[sl.status].className
                          }`}
                        >
                          {SLICE_STATUS_META[sl.status].label}
                        </span>
                        <span className="text-xs text-neutral-400 tabular-nums">
                          {sl.week_start_date} &mdash; {sl.week_end_date}
                        </span>
                      </div>
                      <div className="font-display text-base font-bold text-[#171717]">
                        {sl.employee_name}
                        <span className="ml-2 font-sans text-xs font-normal text-neutral-500">
                          {sl.employee_department} &bull; {sl.employee_email}
                        </span>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-3 shrink-0">
                      <div className="px-3.5 py-1.5 rounded-full bg-[#F7F7F8] border border-neutral-200 text-sm font-extrabold text-[#171717] tabular-nums">
                        {sl.total_hours}h
                      </div>

                      {sl.status === "pending" && (
                        <>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => void handleApproveSlice(sl)}
                            className="inline-flex items-center gap-1.5 rounded-full bg-[#171717] hover:bg-emerald-600 text-white text-xs font-semibold px-4 py-2 transition cursor-pointer disabled:opacity-50"
                          >
                            <Check className="w-3.5 h-3.5" />
                            Approve
                          </button>
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => {
                              setRejectTarget(sl);
                              setRejectNote("");
                            }}
                            className="inline-flex items-center gap-1.5 rounded-full border border-neutral-200 hover:border-red-300 hover:bg-red-50 hover:text-red-700 text-neutral-700 text-xs font-semibold px-4 py-2 transition cursor-pointer"
                          >
                            <XCircle className="w-3.5 h-3.5" />
                            Reject
                          </button>
                        </>
                      )}
                    </div>
                  </div>

                  {/* Entries visible ONLY for this approver's slice */}
                  <div className="divide-y divide-neutral-100">
                    {sl.entries.map((entry) => {
                      const srcMeta = SOURCE_META[entry.source] ?? SOURCE_META.manual;
                      const canInspectLogs =
                        !sl.titles_hidden_by_privacy &&
                        entry.evidence_json &&
                        entry.evidence_json.length > 0;
                      const isAppExpanded = Boolean(expandedEvidence[`app-${entry.id}`]);
                      return (
                        <div key={entry.id} className="px-5 py-3 text-xs space-y-2">
                          <div className="flex items-center justify-between gap-4">
                            <div className="space-y-0.5 min-w-0">
                              <div className="flex flex-wrap items-center gap-2">
                                <span className="font-mono text-neutral-500 tabular-nums">
                                  {entry.entry_date}
                                </span>
                                <span
                                  className={`text-[10px] font-semibold px-2 py-0.5 rounded-full ${srcMeta.className}`}
                                >
                                  {srcMeta.label}
                                </span>
                              </div>
                              <div className="text-sm font-semibold text-[#171717]">{entry.title}</div>
                              {entry.notes && <div className="text-neutral-500">{entry.notes}</div>}
                              {canInspectLogs && (
                                <button
                                  type="button"
                                  onClick={() =>
                                    setExpandedEvidence((prev) => ({
                                      ...prev,
                                      [`app-${entry.id}`]: !prev[`app-${entry.id}`],
                                    }))
                                  }
                                  className="inline-flex items-center gap-1 text-[11px] font-semibold text-neutral-500 hover:text-[#171717] pt-0.5 cursor-pointer"
                                >
                                  <GitBranch className="w-3 h-3" />
                                  {entry.evidence_json.length} grouped source log(s)
                                  {isAppExpanded ? (
                                    <ChevronUp className="w-3 h-3" />
                                  ) : (
                                    <ChevronDown className="w-3 h-3" />
                                  )}
                                </button>
                              )}
                            </div>
                            <div className="text-right shrink-0">
                              <span className="font-display text-sm font-extrabold text-[#171717] tabular-nums block leading-tight">
                                {entry.hours}h
                              </span>
                              <span className="text-[10px] font-medium text-neutral-400 tabular-nums">
                                {formatMinutesLabel(entry.hours)}
                              </span>
                            </div>
                          </div>

                          {canInspectLogs && isAppExpanded && (() => {
                            const sessions = groupEvidenceIntoSessions(entry.evidence_json);
                            const showSessionHeaders = sessions.length > 1;
                            return (
                              <div className="rounded-xl bg-[#F7F7F8] border border-neutral-200/80 p-2.5 space-y-2">
                                {sessions.map((sess) => (
                                  <div key={`app-${entry.id}-s${sess.sessionIndex}`} className="space-y-1">
                                    {showSessionHeaders && (
                                      <div className="flex flex-wrap items-center gap-2 px-2 pb-1 border-b border-neutral-200/80 text-[10px]">
                                        <span className="font-bold uppercase tracking-wider text-[#171717]">
                                          Session {sess.sessionIndex}
                                        </span>
                                        <span className="font-mono text-neutral-500 tabular-nums">
                                          {new Date(sess.startedAt).toLocaleTimeString([], {
                                            hour: "2-digit",
                                            minute: "2-digit",
                                          })}
                                          {" – "}
                                          {new Date(sess.endedAt).toLocaleTimeString([], {
                                            hour: "2-digit",
                                            minute: "2-digit",
                                          })}
                                        </span>
                                        <span className="px-1.5 py-0.5 rounded bg-white border border-neutral-200 font-semibold text-neutral-700 tabular-nums">
                                          {formatSecondsCompact(sess.durationSeconds)}
                                        </span>
                                      </div>
                                    )}
                                    {sess.items.map((ev, idx) => (
                                      <button
                                        key={`app-${entry.id}-s${sess.sessionIndex}-ev-${idx}`}
                                        type="button"
                                        onClick={() =>
                                          setSelectedEvidence({
                                            entryTitle: entry.title,
                                            projectLabel: sl.project_code
                                              ? `${sl.project_code} — ${sl.project_name}`
                                              : sl.project_name,
                                            item: ev,
                                          })
                                        }
                                        className="w-full text-left flex flex-wrap items-center justify-between gap-2 px-2.5 py-2 rounded-lg hover:bg-white border border-transparent hover:border-neutral-200/90 transition text-[11px] cursor-pointer group"
                                      >
                                        <div className="flex items-center gap-2 min-w-0">
                                          <span className="uppercase font-bold text-neutral-500 shrink-0">
                                            {ev.provider.replace("_", " ")}
                                          </span>
                                          <span className="text-neutral-700 group-hover:text-[#171717] font-medium truncate">
                                            {ev.title}
                                          </span>
                                        </div>
                                        <span className="text-[10px] font-semibold text-[#E91D27]">
                                          Details &rarr;
                                        </span>
                                      </button>
                                    ))}
                                  </div>
                                ))}
                              </div>
                            );
                          })()}
                        </div>
                      );
                    })}
                  </div>

                  {sl.decision_note && sl.status !== "pending" && (
                    <div className="px-5 py-2.5 bg-[#FAFAFB] border-t border-neutral-100 text-xs text-neutral-500">
                      <strong>{sl.decided_by_name || sl.approver_name}:</strong> {sl.decision_note}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* ==================== ADD / EDIT ENTRY MODAL ==================== */}
      {entryModalOpen && timesheet && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 w-full max-w-md p-6 shadow-xl">
            <div className="flex items-center justify-between mb-4">
              <h2 className="font-display text-lg font-bold text-[#171717]">
                {editingEntry ? "Edit Timesheet Entry" : "Add Timesheet Entry"}
              </h2>
              <button
                type="button"
                onClick={() => setEntryModalOpen(false)}
                className="p-1 rounded-lg text-neutral-400 hover:text-[#171717] cursor-pointer"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <form onSubmit={handleSaveEntry} className="space-y-3.5">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Date</label>
                  <input
                    type="date"
                    required
                    value={entryForm.entry_date}
                    onChange={(e) => setEntryForm({ ...entryForm, entry_date: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Hours</label>
                  <input
                    type="number"
                    step="0.01"
                    min="0.01"
                    required
                    value={entryForm.hours}
                    onChange={(e) => setEntryForm({ ...entryForm, hours: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm tabular-nums"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-neutral-500 mb-1">
                  Project / Category
                </label>
                <select
                  value={entryForm.project_id}
                  onChange={(e) => setEntryForm({ ...entryForm, project_id: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm bg-white"
                >
                  <option value="">Internal / Non-Project (Manager Approval)</option>
                  {timesheet.available_projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.code} — {p.name}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block text-xs font-semibold text-neutral-500 mb-1">
                  Task / Activity
                </label>
                <input
                  required
                  value={entryForm.title}
                  onChange={(e) => setEntryForm({ ...entryForm, title: e.target.value })}
                  placeholder="e.g. SCRUM-12: Implement OAuth callback"
                  className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                />
              </div>

              <div>
                <label className="block text-xs font-semibold text-neutral-500 mb-1">
                  Notes (Optional)
                </label>
                <input
                  value={entryForm.notes}
                  onChange={(e) => setEntryForm({ ...entryForm, notes: e.target.value })}
                  placeholder="Additional context..."
                  className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                />
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setEntryModalOpen(false)}
                  className="px-4 py-2 rounded-full text-sm font-semibold text-neutral-600 hover:bg-neutral-100 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="px-5 py-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-sm font-semibold transition cursor-pointer disabled:opacity-50"
                >
                  {busy ? "Saving..." : "Save Entry"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ==================== SOURCE LOG DETAIL TILE MODAL ==================== */}
      {selectedEvidence && (() => {
        const ev = selectedEvidence.item;
        const meta = (ev.metadata ?? {}) as Record<string, unknown>;
        const changes = Array.isArray(meta.changes)
          ? (meta.changes as Array<{ field?: string; from?: string; to?: string }>)
          : [];
        const issueKey = typeof meta.issue_key === "string" ? meta.issue_key : "";
        const statusVal = typeof meta.status === "string" ? meta.status : "";
        const issueType = typeof meta.issue_type === "string" ? meta.issue_type : "";
        const priority = typeof meta.priority === "string" ? meta.priority : "";
        const author = typeof meta.author === "string" ? meta.author : "";
        const repo = typeof meta.repo === "string" ? meta.repo : "";
        const sha = typeof meta.sha === "string" ? meta.sha : "";
        const branch = typeof meta.branch === "string" ? meta.branch : "";
        const prState = typeof meta.state === "string" ? meta.state : "";
        const timeSpent = typeof meta.time_spent === "string" ? meta.time_spent : "";
        const calendarName = typeof meta.calendar_name === "string" ? meta.calendar_name : "";
        const location = typeof meta.location === "string" ? meta.location : "";
        const organizer = typeof meta.organizer === "string" ? meta.organizer : "";
        const attendeesCount =
          typeof meta.attendees_count === "number" ? meta.attendees_count : null;
        const commitMsg = typeof meta.commit_message === "string" ? meta.commit_message : "";
        const description = typeof meta.description === "string" ? meta.description : "";
        const comment = typeof meta.comment === "string" ? meta.comment : "";
        const detailText =
          commitMsg ||
          comment ||
          description ||
          ev.detail ||
          (typeof meta.change === "string" ? meta.change : "");

        const kindLabel =
          (ev.kind && EVIDENCE_KIND_LABELS[ev.kind]) ||
          ev.provider.replace("_", " ");
        const openLabel =
          PROVIDER_OPEN_LABELS[ev.provider] || "Open External Resource";

        const startDateObj = new Date(ev.started_at);
        const endDateObj = ev.ended_at ? new Date(ev.ended_at) : null;

        return (
          <div
            className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4"
            onClick={() => setSelectedEvidence(null)}
          >
            <div
              className="bg-white rounded-2xl border border-neutral-200 w-full max-w-lg shadow-xl overflow-hidden"
              onClick={(e) => e.stopPropagation()}
            >
              {/* Tile Header */}
              <div className="px-6 py-4 bg-[#FAFAFB] border-b border-neutral-200/80 flex items-start justify-between gap-3">
                <div className="space-y-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-[10px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-[#171717] text-white">
                      {ev.provider.replace("_", " ")}
                    </span>
                    <span className="text-[11px] font-semibold px-2.5 py-0.5 rounded-full bg-neutral-200/70 text-neutral-700">
                      {kindLabel}
                    </span>
                    {issueKey && (
                      <span className="font-mono text-[11px] font-bold text-[#E91D27]">
                        {issueKey}
                      </span>
                    )}
                    {prState && (
                      <span className="text-[10px] font-bold uppercase px-2 py-0.5 rounded-full bg-indigo-50 text-indigo-700 border border-indigo-200">
                        {prState}
                      </span>
                    )}
                  </div>
                  <h2 className="font-display text-base font-bold text-[#171717] leading-snug pt-0.5">
                    {ev.title}
                  </h2>
                  <p className="text-[11px] text-neutral-500">
                    {selectedEvidence.projectLabel} &bull; Entry: {selectedEvidence.entryTitle}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setSelectedEvidence(null)}
                  className="p-1.5 rounded-lg text-neutral-400 hover:text-[#171717] hover:bg-neutral-200/60 cursor-pointer shrink-0"
                >
                  <X className="w-4 h-4" />
                </button>
              </div>

              {/* Tile Body */}
              <div className="p-6 space-y-4 max-h-[70vh] overflow-y-auto">
                {/* Timestamp & Context Grid */}
                <div className="grid grid-cols-2 gap-2.5 text-xs">
                  <div className="rounded-xl bg-[#F7F7F8] border border-neutral-200/70 p-3">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-neutral-400">
                      Timestamp
                    </div>
                    <div className="font-semibold text-[#171717] mt-0.5 tabular-nums">
                      {startDateObj.toLocaleDateString()} &middot;{" "}
                      {startDateObj.toLocaleTimeString([], {
                        hour: "2-digit",
                        minute: "2-digit",
                      })}
                      {endDateObj
                        ? ` – ${endDateObj.toLocaleTimeString([], {
                            hour: "2-digit",
                            minute: "2-digit",
                          })}`
                        : ""}
                    </div>
                  </div>

                  <div className="rounded-xl bg-[#F7F7F8] border border-neutral-200/70 p-3">
                    <div className="text-[10px] font-bold uppercase tracking-wider text-neutral-400">
                      {timeSpent
                        ? "Logged Time"
                        : ev.duration_minutes
                        ? "Duration"
                        : author
                        ? "Actor"
                        : "Source"}
                    </div>
                    <div className="font-semibold text-[#171717] mt-0.5 truncate">
                      {timeSpent ||
                        (ev.duration_minutes ? `${ev.duration_minutes} min` : null) ||
                        author ||
                        kindLabel}
                    </div>
                  </div>
                </div>

                {/* Structured Metadata Pills */}
                {(statusVal ||
                  issueType ||
                  priority ||
                  repo ||
                  sha ||
                  branch ||
                  calendarName ||
                  location ||
                  organizer ||
                  (attendeesCount !== null && attendeesCount > 0) ||
                  (author && (timeSpent || ev.duration_minutes))) && (
                  <div className="flex flex-wrap gap-2 text-[11px]">
                    {author && (timeSpent || ev.duration_minutes) && (
                      <span className="px-2.5 py-1 rounded-lg bg-neutral-100 text-neutral-700">
                        <strong>By:</strong> {author}
                      </span>
                    )}
                    {issueType && (
                      <span className="px-2.5 py-1 rounded-lg bg-neutral-100 text-neutral-700">
                        <strong>Type:</strong> {issueType}
                      </span>
                    )}
                    {statusVal && (
                      <span className="px-2.5 py-1 rounded-lg bg-blue-50 text-blue-700 border border-blue-200/70">
                        <strong>Status:</strong> {statusVal}
                      </span>
                    )}
                    {priority && (
                      <span className="px-2.5 py-1 rounded-lg bg-neutral-100 text-neutral-700">
                        <strong>Priority:</strong> {priority}
                      </span>
                    )}
                    {repo && (
                      <span className="px-2.5 py-1 rounded-lg bg-neutral-100 text-neutral-700 font-mono">
                        {repo}
                      </span>
                    )}
                    {sha && (
                      <span className="px-2.5 py-1 rounded-lg bg-neutral-100 text-neutral-700 font-mono">
                        sha: {sha}
                      </span>
                    )}
                    {branch && (
                      <span className="px-2.5 py-1 rounded-lg bg-neutral-100 text-neutral-700 font-mono">
                        {branch}
                      </span>
                    )}
                    {calendarName && (
                      <span className="px-2.5 py-1 rounded-lg bg-emerald-50 text-emerald-700 border border-emerald-200/70">
                        <strong>Calendar:</strong> {calendarName}
                      </span>
                    )}
                    {organizer && (
                      <span className="px-2.5 py-1 rounded-lg bg-neutral-100 text-neutral-700">
                        <strong>Organizer:</strong> {organizer}
                      </span>
                    )}
                    {location && (
                      <span className="px-2.5 py-1 rounded-lg bg-neutral-100 text-neutral-700">
                        <strong>Location:</strong> {location}
                      </span>
                    )}
                    {attendeesCount !== null && attendeesCount > 0 && (
                      <span className="px-2.5 py-1 rounded-lg bg-neutral-100 text-neutral-700">
                        <strong>Attendees:</strong> {attendeesCount}
                      </span>
                    )}
                  </div>
                )}

                {/* Jira Field Changes List */}
                {changes.length > 0 && (
                  <div className="space-y-2">
                    <div className="text-[11px] font-bold uppercase tracking-wider text-neutral-400">
                      What Changed
                    </div>
                    <div className="rounded-xl border border-neutral-200/80 divide-y divide-neutral-100 bg-[#FAFAFB]">
                      {changes.map((ch, i) => (
                        <div
                          key={`${ch.field ?? "field"}-${i}`}
                          className="px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs"
                        >
                          <span className="font-semibold text-[#171717] capitalize">
                            {ch.field || "Field"}
                          </span>
                          <div className="flex items-center gap-1.5 font-mono text-[11px]">
                            <span className="px-2 py-0.5 rounded bg-neutral-200/70 text-neutral-600">
                              {ch.from || "None"}
                            </span>
                            <span className="text-neutral-400">&rarr;</span>
                            <span className="px-2 py-0.5 rounded bg-emerald-50 text-emerald-700 border border-emerald-200/80 font-semibold">
                              {ch.to || "None"}
                            </span>
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Detailed Message / Notes */}
                {(detailText || changes.length === 0) && (
                  <div className="space-y-1.5">
                    <div className="text-[11px] font-bold uppercase tracking-wider text-neutral-400">
                      Activity Details
                    </div>
                    <div className="rounded-xl bg-[#F7F7F8] border border-neutral-200/80 p-3.5 text-xs text-neutral-700 whitespace-pre-wrap leading-relaxed">
                      {detailText ||
                        `Recorded ${kindLabel.toLowerCase()} activity for "${ev.title}".`}
                    </div>
                  </div>
                )}
              </div>

              {/* Tile Footer */}
              <div className="px-6 py-3.5 bg-[#FAFAFB] border-t border-neutral-200/80 flex items-center justify-between gap-3">
                <button
                  type="button"
                  onClick={() => setSelectedEvidence(null)}
                  className="px-4 py-2 rounded-full text-xs font-semibold text-neutral-600 hover:bg-neutral-200/70 cursor-pointer"
                >
                  Close
                </button>
                {ev.url && (
                  <a
                    href={ev.url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1.5 px-4 py-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold transition"
                  >
                    <ExternalLink className="w-3.5 h-3.5" />
                    {openLabel}
                  </a>
                )}
              </div>
            </div>
          </div>
        );
      })()}

      {/* ==================== REJECT SLICE MODAL ==================== */}
      {rejectTarget && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 w-full max-w-md p-6 shadow-xl">
            <h2 className="font-display text-lg font-bold text-[#171717]">
              Request Changes &mdash; {rejectTarget.employee_name}
            </h2>
            <p className="text-xs text-neutral-500 mt-1 mb-4">
              Returning <strong>{rejectTarget.project_name}</strong> ({rejectTarget.total_hours}h) for edits.
            </p>
            <form onSubmit={handleRejectSliceSubmit} className="space-y-3">
              <input
                required
                minLength={3}
                value={rejectNote}
                onChange={(e) => setRejectNote(e.target.value)}
                placeholder="Reason for rejection (required)..."
                className="w-full px-3.5 py-2 rounded-xl border border-neutral-200 text-sm"
              />
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setRejectTarget(null)}
                  className="px-4 py-2 rounded-full text-sm font-semibold text-neutral-600 hover:bg-neutral-100 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="px-5 py-2 rounded-full bg-red-600 hover:bg-red-700 text-white text-sm font-semibold cursor-pointer disabled:opacity-50"
                >
                  Confirm Rejection
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
