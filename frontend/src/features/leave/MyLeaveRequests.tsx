import React, { useEffect, useState } from "react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { inDays, leavePeriod, paidSplit } from "../../shared/leave";
import type { LeaveRequest } from "../../shared/types";
import { SettingsCard, smallButton } from "../settings/SettingsCard";
import { useCardAction } from "../settings/useCardAction";
import { LeaveStatusBadge } from "./LeaveStatusBadge";

// What became of the hours above the balance that the approver asked to keep paid.
const exceptionText = (r: LeaveRequest) => {
  const e = r.paid_exception;
  if (!e) return null;
  if (e.approved !== null) return `${e.hours}h above the limit ${e.approved ? "stay paid" : "are unpaid"}: ${e.signoff_reason}`;
  return r.status === "awaiting_signoff"
    ? `${r.approver_name} asked to keep ${e.hours}h above the limit paid. HR or Leadership must sign this off.`
    : null;
};

export const MyLeaveRequests: React.FC<{ weekly: number; version: number; onChanged: () => void }> = ({
  weekly,
  version,
  onChanged,
}) => {
  const { busy, error, notice, run } = useCardAction();
  const [requests, setRequests] = useState<LeaveRequest[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    apiRequest<LeaveRequest[]>("/api/leave/requests/me")
      .then((list) => {
        if (!live) return;
        setRequests(list);
        setLoadError(null);
      })
      .catch((err) => live && setLoadError(err instanceof ApiError ? err.detail : "Unable to load your requests."));
    return () => {
      live = false;
    };
  }, [version]);

  const withdraw = (r: LeaveRequest) => {
    if (!window.confirm(`Withdraw your request for ${r.type_name}, ${leavePeriod(r)}? You can send a new one later.`)) return;
    void run(async () => {
      try {
        await apiRequest<LeaveRequest>(`/api/leave/requests/${r.id}/withdraw`, { method: "POST" });
        return `Your request for ${leavePeriod(r)} was withdrawn.`;
      } finally {
        onChanged(); // also after a refusal: it was probably decided meanwhile
      }
    }, "We could not confirm the withdrawal. Check the status below.");
  };

  return (
    <SettingsCard
      id="my-requests"
      title="My requests"
      help="You can withdraw a request until it is decided."
      error={error ?? loadError}
      notice={notice}
      wide
    >
      {requests === null ? (
        !loadError && <p className="text-xs text-neutral-500">Loading...</p>
      ) : requests.length === 0 ? (
        <p className="text-xs text-neutral-500">You have not asked for leave yet.</p>
      ) : (
        <ul className="divide-y divide-neutral-100 border-t border-neutral-100">
          {requests.map((r) => (
            <li key={r.id} className="py-3 flex flex-col sm:flex-row sm:items-start justify-between gap-3 text-xs">
              <div className="min-w-0 space-y-1 text-neutral-700 break-words">
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                  <h3 className="font-bold text-[#171717]">{r.type_name}</h3>
                  <LeaveStatusBadge status={r.status} />
                </div>
                <p>{leavePeriod(r)}</p>
                <p className="tabular-nums">
                  {r.total_hours}h ({inDays(r.total_hours, weekly)}), {paidSplit(r)}
                </p>
                <p className="text-neutral-500">Approver: {r.approver_name}</p>
                {r.reason && <p className="text-neutral-500">Your reason: {r.reason}</p>}
                {r.decision_reason && <p>Decision: {r.decision_reason}</p>}
                {exceptionText(r) && <p>{exceptionText(r)}</p>}
              </div>
              {r.can_withdraw && (
                <button
                  type="button"
                  disabled={busy}
                  aria-label={`Withdraw ${r.type_name}, ${leavePeriod(r)}`}
                  onClick={() => withdraw(r)}
                  className={`${smallButton} self-start`}
                >
                  Withdraw
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </SettingsCard>
  );
};
