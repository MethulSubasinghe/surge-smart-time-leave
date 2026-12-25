import React, { useEffect, useState } from "react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { dateLabel, withReadableDates } from "../../shared/dates";
import type { LeaveCorrection, LeaveCorrectionNeeded } from "../../shared/types";
import { ReasonDialog } from "../approvals/ReasonDialog";
import { SettingsCard, smallButton } from "../settings/SettingsCard";
import { useCardAction } from "../settings/useCardAction";

const weeksText = (c: LeaveCorrectionNeeded) =>
  c.weeks.map((w) => `week of ${dateLabel(w.week_start)}, ${w.hours}h`).join("; ");

export const HrLeaveCorrections: React.FC<{ version: number; onChanged: () => void }> = ({ version, onChanged }) => {
  const { busy, error, notice, setError, run } = useCardAction();
  const [items, setItems] = useState<LeaveCorrectionNeeded[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [returning, setReturning] = useState<LeaveCorrectionNeeded | null>(null);

  useEffect(() => {
    let live = true;
    apiRequest<LeaveCorrectionNeeded[]>("/api/timesheets/leave-corrections")
      .then((list) => {
        if (!live) return;
        setItems(list);
        setLoadError(null);
      })
      .catch((err) => live && setLoadError(err instanceof ApiError ? err.detail : "Unable to load the corrections."));
    return () => {
      live = false;
    };
  }, [version]);

  const returnSheets = (c: LeaveCorrectionNeeded, reason: string) =>
    void run(async () => {
      try {
        const { returned_weeks } = await apiRequest<LeaveCorrection>("/api/timesheets/leave-corrections", {
          method: "POST",
          body: JSON.stringify({ leave_request_id: c.leave_request_id, action: "return_sheets", reason }),
        });
        setReturning(null);
        return `${c.user_name}'s timesheet went back for the week of ${returned_weeks.map(dateLabel).join(", ")}.`;
      } finally {
        onChanged();
      }
    }, "We could not confirm that the timesheet went back. Check whether it is still in this list.");

  return (
    <SettingsCard
      id="leave-corrections"
      title={`Timesheets that miss approved leave${items ? ` (${items.length})` : ""}`}
      help="For HR. This leave was approved after the timesheet was submitted. Your own leave is not listed: another HR team member corrects it."
      error={error ? withReadableDates(error) : loadError}
      notice={notice}
      focusNotice
      wide
    >
      {items === null ? (
        !loadError && <p className="text-xs text-neutral-500">Loading...</p>
      ) : items.length === 0 ? (
        <p className="text-xs text-neutral-500">No timesheet needs a correction.</p>
      ) : (
        <ul className="divide-y divide-neutral-100 border-t border-neutral-100">
          {items.map((c) => (
            <li key={c.leave_request_id} className="py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-3 text-xs text-neutral-700">
              <div>
                <h3 className="font-bold text-[#171717]">{c.user_name}</h3>
                <p className="tabular-nums">Missing leave: {weeksText(c)}</p>
              </div>
              <button
                type="button"
                disabled={busy}
                aria-label={`Return the timesheet of ${c.user_name}, ${weeksText(c)}`}
                onClick={() => {
                  setError(null);
                  setReturning(c);
                }}
                className={`${smallButton} self-start sm:self-auto shrink-0`}
              >
                Return the timesheet
              </button>
            </li>
          ))}
        </ul>
      )}
      {returning && (
        <ReasonDialog
          title="Return the timesheet"
          about={`${returning.user_name}, missing leave: ${weeksText(returning)}. After the employee submits again, the timesheet shows the leave and both approvals run again.`}
          label="Reason (required, at least 3 characters)"
          help="The employee sees this reason."
          submitLabel="Return"
          busy={busy}
          error={error && withReadableDates(error)}
          onSubmit={(reason) => returnSheets(returning, reason)}
          onClose={() => setReturning(null)}
        />
      )}
    </SettingsCard>
  );
};
