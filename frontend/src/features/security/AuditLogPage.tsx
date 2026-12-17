import React, { useCallback, useEffect, useState } from "react";
import { RefreshCw, Search, ShieldAlert } from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import type { AuditLogEntry } from "../../shared/types";

export const AuditLogPage: React.FC = () => {
  const [logs, setLogs] = useState<AuditLogEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [eventFilter, setEventFilter] = useState("");
  const [actorSearch, setActorSearch] = useState("");

  const loadLogs = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams();
      if (statusFilter) params.set("status", statusFilter);
      if (eventFilter) params.set("event_type", eventFilter);
      if (actorSearch.trim()) params.set("actor_email", actorSearch.trim());
      params.set("limit", "120");
      const data = await apiRequest<AuditLogEntry[]>(
        `/api/security/audit-logs?${params.toString()}`
      );
      setLogs(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to load security audit logs.");
    } finally {
      setLoading(false);
    }
  }, [statusFilter, eventFilter, actorSearch]);

  useEffect(() => {
    void loadLogs();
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
            placeholder="Filter by actor email..."
            className="w-full pl-10 pr-4 py-2 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm focus:outline-none focus:bg-white focus:border-[#171717]"
          />
        </div>

        <select
          value={eventFilter}
          onChange={(e) => setEventFilter(e.target.value)}
          className="px-3.5 py-2 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm focus:outline-none focus:border-[#171717]"
        >
          <option value="">All Event Types</option>
          <option value="auth.login_success">auth.login_success</option>
          <option value="auth.demo_login">auth.demo_login</option>
          <option value="auth.login_failed">auth.login_failed</option>
          <option value="auth.account_locked">auth.account_locked</option>
          <option value="auth.token_reuse_detected">auth.token_reuse_detected</option>
          <option value="rbac.denied">rbac.denied</option>
          <option value="user.created">user.created</option>
          <option value="user.deactivated">user.deactivated</option>
          <option value="user.password_reset">user.password_reset</option>
          <option value="account_request.onboarding_submitted">account_request.onboarding_submitted</option>
          <option value="account_request.deactivation_submitted">account_request.deactivation_submitted</option>
          <option value="account_request.rejected">account_request.rejected</option>
          <option value="integrations.org_connected">integrations.org_connected</option>
          <option value="integrations.org_tested">integrations.org_tested</option>
          <option value="integrations.org_disconnected">integrations.org_disconnected</option>
          <option value="project.member_assigned">project.member_assigned</option>
          <option value="project.member_removed">project.member_removed</option>
          <option value="project.resource_access_requested">project.resource_access_requested</option>
          <option value="project.resource_access_granted">project.resource_access_granted</option>
          <option value="project.resource_access_rejected">project.resource_access_rejected</option>
          <option value="project.resource_access_revoked">project.resource_access_revoked</option>
        </select>

        <select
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
