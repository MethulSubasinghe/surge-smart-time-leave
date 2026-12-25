import React, { useEffect, useState } from "react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { addDays, dateLabel, dateRange, fullDateLabel, withReadableDates } from "../../shared/dates";
import { LEAVE_STATUS_LABELS, paidSplit } from "../../shared/leave";
import type { HrLeaveRequest, LeaveCorrection, LeaveRequestStatus } from "../../shared/types";
import { ReasonDialog } from "../approvals/ReasonDialog";
import { inputClass, labelClass, SettingsCard, smallButton } from "../settings/SettingsCard";
import { useCardAction } from "../settings/useCardAction";
import { LeaveStatusBadge } from "./LeaveStatusBadge";

// This list does not say which days cost hours, so the server refuses a public holiday and a day that was already
// removed. Weekends never cost any.
const weekdaysOf = (r: Pick<HrLeaveRequest, "start_date" | "end_date">) => {
  const days: string[] = [];
  for (let day = r.start_date; day <= r.end_date; day = addDays(day, 1))
    if (![0, 6].includes(new Date(day).getUTCDay())) days.push(day);
  return days;
};
console.assert(
  weekdaysOf({ start_date: "2026-12-31", end_date: "2027-01-04" }).join() === "2026-12-31,2027-01-01,2027-01-04",
  "weekdaysOf must leave out the weekend"
);

interface Props {
  myId: string;
  version: number;
  onChanged: () => void;
}

export const HrLeaveRequests: React.FC<Props> = ({ myId, version, onChanged }) => {
  const { busy, error: actionError, notice, setError: setActionError, run } = useCardAction();
  const [correcting, setCorrecting] = useState<HrLeaveRequest | null>(null);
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

  const correct = (r: HrLeaveRequest, days: string[] | null, reason: string) =>
    void run(async () => {
      try {
        const { returned_weeks: weeks } = await apiRequest<LeaveCorrection>("/api/timesheets/leave-corrections", {
          method: "POST",
          body: JSON.stringify({
            leave_request_id: r.id,
            reason,
            ...(days ? { action: "remove_days", days } : { action: "cancel" }),
          }),
        });
        setCorrecting(null);
        return (
          `${r.user_name}'s leave was ${days ? "changed" : "cancelled"}. ` +
          (weeks.length > 0
            ? `The timesheet went back to the employee for the week of ${weeks.map(dateLabel).join(", ")}.`
            : "No submitted timesheet had to change.")
        );
      } finally {
        onChanged();
      }
    }, "We could not confirm the correction. Check this leave in the list before you try again.");

  return (
    <SettingsCard
      id="all-requests"
      title="Everyone's requests"
      help="For HR. Types and reasons of leave are not shown here."
      error={actionError ? withReadableDates(actionError) : error}
      notice={notice}
      focusNotice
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
                {["Employee", "Dates", "Hours", "Status", "Approver", "Correction"].map((h) => (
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
                  <td className="px-4 py-3">
                    {(r.status === "approved" || r.status === "cancellation_requested") &&
                      (r.user_id === myId ? (
                        <span className="text-neutral-500">Another HR team member corrects yours</span>
                      ) : (
                        <button
                          type="button"
                          disabled={busy}
                          aria-label={`Correct ${r.user_name}'s leave, ${dateRange(r.start_date, r.end_date)}`}
                          onClick={() => {
                            setActionError(null);
                            setCorrecting(r);
                          }}
                          className={smallButton}
                        >
                          Correct
                        </button>
                      ))}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {correcting && (
        <CorrectLeaveDialog
          request={correcting}
          busy={busy}
          error={actionError && withReadableDates(actionError)}
          onSubmit={(days, reason) => correct(correcting, days, reason)}
          onClose={() => setCorrecting(null)}
        />
      )}
    </SettingsCard>
  );
};

const CorrectLeaveDialog: React.FC<{
  request: HrLeaveRequest;
  busy: boolean;
  error: string | null;
  onSubmit: (days: string[] | null, reason: string) => void; // null = the whole leave
  onClose: () => void;
}> = ({ request: r, busy, error, onSubmit, onClose }) => {
  const [whole, setWhole] = useState(true);
  const [days, setDays] = useState<string[]>([]);
  const weekdays = weekdaysOf(r);

  return (
    <ReasonDialog
      title="Correct leave"
      about={`${r.user_name}, ${dateRange(r.start_date, r.end_date)}: ${r.total_hours}h, ${paidSplit(r)}.`}
      label="Reason (required, at least 3 characters)"
      help="The employee sees this reason."
      submitLabel={whole ? "Cancel the leave" : "Remove the days"}
      blocked={!whole && days.length === 0}
      busy={busy}
      error={error}
      onSubmit={(reason) => onSubmit(whole ? null : days, reason)}
      onClose={onClose}
    >
      <fieldset className="space-y-2 text-xs text-neutral-700">
        <legend className="font-semibold mb-1">What should change?</legend>
        <label className="flex items-center gap-2 cursor-pointer">
          <input type="radio" name="correction" checked={whole} onChange={() => setWhole(true)} className="accent-[#171717]" />
          Cancel the whole leave
        </label>
        {weekdays.length > 1 && (
          <label className="flex items-center gap-2 cursor-pointer">
            <input type="radio" name="correction" checked={!whole} onChange={() => setWhole(false)} className="accent-[#171717]" />
            Remove some days
          </label>
        )}
      </fieldset>
      {!whole && (
        <fieldset className="max-h-40 overflow-y-auto rounded-xl border border-neutral-200 p-3 text-xs text-neutral-700 space-y-1.5">
          <legend className="font-semibold px-1">Days to remove</legend>
          {weekdays.map((day) => (
            <label key={day} className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={days.includes(day)}
                onChange={(e) => setDays(e.target.checked ? [...days, day] : days.filter((d) => d !== day))}
                className="accent-[#171717]"
              />
              {fullDateLabel(day)}
            </label>
          ))}
        </fieldset>
      )}
      <p className="text-xs text-neutral-700">
        {whole ? "This leave no longer counts." : "The chosen days no longer count as leave."} A submitted timesheet that
        shows them goes back to the employee. After it is submitted again, both approvals run again.
      </p>
    </ReasonDialog>
  );
};
