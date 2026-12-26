import React, { useCallback, useEffect, useState } from "react";
import { RefreshCw, Search, ShieldAlert } from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import type { AuditLogEntry, User } from "../../shared/types";

// Exact names the backend writes; the filter is an exact match, so free text must be a full name.
// shortcut: hand-copied from the backend audit writers; drift only hides a suggestion, update when event names change
const EVENT_TYPES = [
  "auth.login_success", "auth.login_failed", "auth.login_blocked_locked", "auth.account_locked",
  "auth.demo_login", "auth.logout", "auth.logout_all", "auth.password_changed", "auth.password_change_failed",
  "auth.session_revoked", "auth.token_refreshed", "auth.token_reuse_detected",
  "user.created", "user.updated", "user.activated", "user.deactivated", "user.unlocked",
  "user.password_reset", "user.sessions_force_revoked",
  "account_request.onboarding_submitted", "account_request.deactivation_submitted",
  "account_request.reactivation_submitted", "account_request.cancelled", "account_request.rejected",
  "privacy.updated", "rbac.denied",
  "project.creation_requested", "project.approved", "project.rejected", "project.cancelled",
  "project.pm_reassigned", "project.member_added", "project.member_removed",
  "project.resource_registered", "project.resource_retired", "project.closed", "project.allocation_changed",
  "access_request.created", "access_request.approved", "access_request.rejected",
  "access_request.revoke_raised", "access_request.cancelled",
  "external_identity.linked", "external_identity.corrected", "external_identity.self_connected", "external_identity.self_connect_refused",
  "evidence.assigned", "calendar.connected", "calendar.disconnected",
  "calendar.leave_events_on", "calendar.leave_events_off",
  "timesheet.line_added", "timesheet.line_edited", "timesheet.submitted", "timesheet.group_approved",
  "timesheet.approved", "timesheet.returned", "timesheet.reopened", "settings.variance_changed",
  "leave.requested", "leave.withdrawn", "leave.approved", "leave.rejected",
  "leave.signoff_requested", "leave.signoff_cancelled", "leave.paid_exception_approved", "leave.paid_exception_refused",
  "leave.cancellation_requested", "leave.cancelled", "leave.cancellation_refused", "leave.corrected",
  "leave.type_created", "leave.type_updated", "leave.policy_added", "leave.policy_corrected",
  "leave.holiday_added", "leave.holiday_deleted", "leave.balance_adjusted",
  "report.exported",
];

export const AuditLogPage: React.FC = () => {
  const [logs, setLogs] = useState<AuditLogEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [eventFilter, setEventFilter] = useState("");
  const [actorSearch, setActorSearch] = useState("");
  const [targetUserId, setTargetUserId] = useState("");
  const [recordId, setRecordId] = useState("");
  const [since, setSince] = useState("");
  const [until, setUntil] = useState("");
  const [people, setPeople] = useState<User[]>([]);

  useEffect(() => {
    apiRequest<User[]>("/api/users").then(setPeople).catch(() => setPeople([]));
  }, []);

  // isLive drops a response that lands after a filter changed.
  const loadLogs = useCallback(async (isLive: () => boolean = () => true) => {
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams();
      if (statusFilter) params.set("status", statusFilter);
      if (eventFilter.trim()) params.set("event_type", eventFilter.trim());
      if (targetUserId) params.set("target_user_id", targetUserId);
      if (recordId.trim()) params.set("record_id", recordId.trim());
      if (since) params.set("since", since);
      if (until) params.set("until", until);
      if (actorSearch.trim()) params.set("actor_email", actorSearch.trim());
      params.set("limit", "120");
      const data = await apiRequest<AuditLogEntry[]>(
        `/api/security/audit-logs?${params.toString()}`
      );
      if (isLive()) setLogs(data);
    } catch (err) {
      if (isLive()) setError(err instanceof ApiError ? err.detail : "Unable to load security audit logs.");
    } finally {
      if (isLive()) setLoading(false);
    }
  }, [statusFilter, eventFilter, actorSearch, targetUserId, recordId, since, until]);

  useEffect(() => {
    let live = true;
    void loadLogs(() => live);
    return () => {
      live = false;
    };
  }, [loadLogs]);

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-4">
        <div className="flex items-start gap-3.5">
          <span className="w-1.5 self-stretch rounded-full bg-[#E91D27] shrink-0" />
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.14em] text-[#E91D27]">
              Immutable Security Trail (JSONB)
            </p>
            <h1 className="font-display text-2xl font-extrabold text-[#171717] mt-0.5">
              Security Audit Logs
            </h1>
            <p className="text-sm text-neutral-500 mt-1">
              Real-time log of authentications, token replay alerts, lockouts, RBAC denials, PM elevations, and account changes.
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={() => void loadLogs()}
          className="inline-flex items-center gap-1.5 rounded-full bg-white border border-neutral-200 hover:border-[#171717] text-xs font-semibold px-4 py-2 transition cursor-pointer shrink-0"
        >
          <RefreshCw className="w-3.5 h-3.5" />
          Refresh
        </button>
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 flex items-center gap-2">
          <ShieldAlert className="w-4 h-4 shrink-0" />
          {error}
        </div>
      )}

      {/* Filter Bar */}
      <div className="bg-white rounded-2xl border border-neutral-200/90 p-4 flex flex-col sm:flex-row gap-3">
        <div className="relative flex-1">
          <Search className="w-4 h-4 text-neutral-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={actorSearch}
            onChange={(e) => setActorSearch(e.target.value)}
            aria-label="Actor email"
            placeholder="Filter by actor email..."
            className="w-full pl-10 pr-4 py-2 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm focus:outline-none focus:bg-white focus:border-[#171717]"
          />
        </div>

        <input
          type="text"
          list="audit-event-types"
          aria-label="Event type"
          value={eventFilter}
          onChange={(e) => setEventFilter(e.target.value)}
          placeholder="All event types"
          className="px-3.5 py-2 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm focus:outline-none focus:border-[#171717]"
        />
        <datalist id="audit-event-types">
          {EVENT_TYPES.map((t) => (
            <option key={t} value={t} />
          ))}
        </datalist>

        <select
          aria-label="Outcome"
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="px-3.5 py-2 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm focus:outline-none focus:border-[#171717]"
        >
          <option value="">All Outcomes</option>
          <option value="success">Success</option>
          <option value="failure">Failure</option>
          <option value="denied">Denied</option>
        </select>
      </div>

      <div className="bg-white rounded-2xl border border-neutral-200/90 p-4 grid grid-cols-1 sm:grid-cols-4 gap-3">
        <label className="block text-xs font-semibold text-neutral-600">
          Employee
          <select
            value={targetUserId}
            onChange={(e) => setTargetUserId(e.target.value)}
            className="mt-1 w-full px-3.5 py-2 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm font-normal focus:outline-none focus:border-[#171717]"
          >
            <option value="">Anyone</option>
            {people.map((u) => (
              <option key={u.id} value={u.id}>
                {u.full_name} ({u.email})
              </option>
            ))}
          </select>
        </label>
        <label className="block text-xs font-semibold text-neutral-600">
          Record id
          <input
            type="text"
            maxLength={36}
            value={recordId}
            onChange={(e) => setRecordId(e.target.value)}
            placeholder="Project, timesheet or request id"
            className="mt-1 w-full px-3.5 py-2 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm font-normal focus:outline-none focus:border-[#171717]"
          />
        </label>
        <label className="block text-xs font-semibold text-neutral-600">
          From
          <input
            type="date"
            value={since}
            onChange={(e) => setSince(e.target.value)}
            className="mt-1 w-full px-3.5 py-2 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm font-normal focus:outline-none focus:border-[#171717]"
          />
        </label>
        <label className="block text-xs font-semibold text-neutral-600">
          To (inclusive)
          <input
            type="date"
            value={until}
            min={since || undefined}
            onChange={(e) => setUntil(e.target.value)}
            className="mt-1 w-full px-3.5 py-2 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm font-normal focus:outline-none focus:border-[#171717]"
          />
        </label>
      </div>

      {/* Audit Table */}
      <div className="bg-white rounded-2xl border border-neutral-200/90 overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-neutral-200 bg-[#FAFAFB] text-[11px] font-bold uppercase tracking-wider text-neutral-500">
                <th className="py-3.5 px-5">Timestamp</th>
                <th className="py-3.5 px-4">Event</th>
                <th className="py-3.5 px-4">Outcome</th>
                <th className="py-3.5 px-4">Actor</th>
                <th className="py-3.5 px-5">Detail &amp; Metadata</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-100 text-xs">
              {loading ? (
                <tr>
                  <td colSpan={5} className="py-10 text-center text-neutral-400">
                    Loading audit events...
                  </td>
                </tr>
              ) : logs.length === 0 ? (
                <tr>
                  <td colSpan={5} className="py-10 text-center text-neutral-400">
                    No matching audit events.
                  </td>
                </tr>
              ) : (
                logs.map((entry) => (
                  <tr key={entry.id} className="hover:bg-neutral-50/70">
                    <td className="py-3 px-5 whitespace-nowrap text-neutral-500 tabular-nums">
                      {new Date(entry.created_at).toLocaleString()}
                    </td>
                    <td className="py-3 px-4 font-mono font-semibold text-[#171717]">
                      {entry.event_type}
                    </td>
                    <td className="py-3 px-4">
                      <span
                        className={`inline-block px-2 py-0.5 rounded-full text-[10px] font-bold uppercase tracking-wider ${
                          entry.status === "success"
                            ? "bg-emerald-50 text-emerald-700"
                            : entry.status === "denied"
                            ? "bg-red-100 text-red-700"
                            : "bg-amber-100 text-amber-800"
                        }`}
                      >
                        {entry.status}
                      </span>
                    </td>
                    <td className="py-3 px-4 text-neutral-700 font-medium">
                      {entry.actor_email ?? "Anonymous"}
                      {entry.ip_address && (
                        <div className="text-[10px] text-neutral-400 tabular-nums">
                          {entry.ip_address}
                        </div>
                      )}
                    </td>
                    <td className="py-3 px-5 text-neutral-600">
                      <div>{entry.detail}</div>
                      {Object.keys(entry.metadata_json || {}).length > 0 && (
                        <code className="mt-1 inline-block text-[10px] bg-neutral-100 text-neutral-600 px-2 py-0.5 rounded">
                          {JSON.stringify(entry.metadata_json)}
                        </code>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
