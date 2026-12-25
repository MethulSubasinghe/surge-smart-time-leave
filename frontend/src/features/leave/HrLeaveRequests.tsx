import React, { useEffect, useState } from "react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { dateRange } from "../../shared/dates";
import { LEAVE_STATUS_LABELS, paidSplit } from "../../shared/leave";
import type { HrLeaveRequest, LeaveRequestStatus } from "../../shared/types";
import { inputClass, labelClass, SettingsCard } from "../settings/SettingsCard";
import { LeaveStatusBadge } from "./LeaveStatusBadge";

export const HrLeaveRequests: React.FC<{ version: number }> = ({ version }) => {
  const [status, setStatus] = useState<LeaveRequestStatus | "">("");
  const [requests, setRequests] = useState<HrLeaveRequest[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    apiRequest<HrLeaveRequest[]>(`/api/leave/requests${status && `?status=${status}`}`)
      .then((list) => {
        if (!live) return;
        setRequests(list);
        setError(null);
      })
      .catch((err) => live && setError(err instanceof ApiError ? err.detail : "Unable to load the leave requests."));
    return () => {
      live = false;
    };
  }, [status, version]);

  return (
    <SettingsCard
      id="all-requests"
      title="Everyone's requests"
      help="For HR. Types and reasons of leave are not shown here."
      error={error}
      notice={null}
      wide
    >
      <label className={`${labelClass} max-w-60`}>
        Status
        <select
          value={status}
          onChange={(e) => {
            setStatus(e.target.value as LeaveRequestStatus | "");
            setRequests(null);
          }}
          className={inputClass}
        >
          <option value="">All</option>
          {Object.entries(LEAVE_STATUS_LABELS).map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </select>
      </label>
      {requests === null ? (
        !error && <p className="text-xs text-neutral-500">Loading...</p>
      ) : requests.length === 0 ? (
        <p className="text-xs text-neutral-500">No requests{status && " with this status"}.</p>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-neutral-200">
          <table className="w-full text-xs">
            <thead className="bg-[#F7F7F8] text-left text-[11px] uppercase tracking-wider text-neutral-500">
              <tr>
                {["Employee", "Dates", "Hours", "Status", "Approver"].map((h) => (
                  <th key={h} scope="col" className="px-4 py-3 font-semibold">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-100">
              {requests.map((r) => (
                <tr key={r.id}>
                  <td className="px-4 py-3 font-semibold text-[#171717]">{r.user_name}</td>
                  <td className="px-4 py-3 min-w-40">{dateRange(r.start_date, r.end_date)}</td>
                  <td className="px-4 py-3 min-w-32 tabular-nums">{r.total_hours}h, {paidSplit(r)}</td>
                  <td className="px-4 py-3"><LeaveStatusBadge status={r.status} /></td>
                  <td className="px-4 py-3 min-w-40">
                    {r.approver_name}
                    {!r.approver_active && (
                      <span className="block font-semibold text-[#E91D27]">
                        Can no longer decide this. Check who manages {r.user_name}.
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </SettingsCard>
  );
};
