import React from "react";
import { RECOVERY, SYNC_ERRORS, whenLabel } from "../../shared/sources";
import type { CalendarLeave, LeaveEntryStatus } from "../../shared/types";

const TITLE = "Show my approved leave in Google Calendar";
const requests = (n: number) => `${n} leave ${n === 1 ? "request" : "requests"}`;

interface Props {
  leave: CalendarLeave;
  canSwitchOn: boolean; // false: the server would refuse it
  switching: "on" | "off" | null;
  blocked: boolean; // something else is under way
  error: string | null;
  onSwitch: (on: boolean) => void;
}

/** The person's own switch for approved leave in their Google Calendar, and how far that is (US24). */
export const LeaveInCalendar: React.FC<Props> = ({ leave, canSwitchOn, switching, blocked, error, onSwitch }) => {
  const count = (status: LeaveEntryStatus) => leave.requests.filter((r) => r.status === status).length;
  const parts = [
    count("written") && `${count("written")} shown in Google Calendar`,
    count("pending") && `${count("pending")} waiting for the next sync`,
    count("failed") && `${count("failed")} failed`,
  ].filter(Boolean);
  const waiting = leave.requests.length;

  return (
    <div className="border-t border-neutral-200 pt-2 space-y-2">
      <div className="flex items-center justify-between gap-4">
        <span id="leave-switch-title" className="font-semibold text-[#171717]">{TITLE}</span>
        {(leave.enabled || canSwitchOn) && (
          <button
            type="button"
            role="switch"
            aria-checked={leave.enabled}
            aria-labelledby="leave-switch-title"
            aria-describedby="leave-switch-help"
            // aria-disabled, not disabled: keeps the keyboard focus on the switch (NFR-19).
            aria-disabled={blocked}
            onClick={() => !blocked && onSwitch(!leave.enabled)}
            className={`relative inline-flex h-6 w-11 shrink-0 rounded-full transition-colors cursor-pointer aria-disabled:opacity-50 ${
              leave.enabled ? "bg-[#E91D27]" : "bg-neutral-200"
            }`}
          >
            <span
              className={`inline-block h-5 w-5 transform rounded-full bg-white shadow transition mt-0.5 ${
                leave.enabled ? "translate-x-5.5" : "translate-x-0.5"
              }`}
            />
          </button>
        )}
      </div>
      <p id="leave-switch-help">
        Entries are called "Out of office", are private and show as busy. They never name the type of leave or the reason.
        Current and coming leave is written at the next sync (Sync now, or opening My timesheet), not at the moment of
        approval. If you delete such an entry or change its title or time in Google, the next sync puts it back.
        {!leave.enabled &&
          canSwitchOn &&
          " Google asks for your permission when you switch this on. The permission stays until you connect again or disconnect, also after you switch this off."}
      </p>
      {switching && (
        <p role="status">{switching === "on" ? "Going to Google..." : "Removing your leave from Google Calendar..."}</p>
      )}
      {error && (
        <p role="alert" className="rounded-xl bg-red-50 border border-red-200 p-3 text-red-700">{error}</p>
      )}
      {leave.enabled && (
        <p>
          <span className="font-semibold">Your leave:</span>{" "}
          {waiting ? `${requests(waiting)}: ${parts.join(", ")}.` : "no current or coming approved leave to show."}
          {leave.last_sync_at && ` Last updated ${whenLabel(leave.last_sync_at)}.`}
        </p>
      )}
      {!leave.enabled && waiting > 0 && (
        <p className="rounded-xl bg-amber-50 border border-amber-200 p-3 text-amber-800">
          This is off, but the entries of {requests(waiting)} still wait to be removed from Google Calendar. Opening
          My timesheet, or Sync now, tries again. If this app no longer has access to events, connect again and allow it: the sync after that removes
          them.
        </p>
      )}
      {leave.last_error_code ? (
        <p role="alert" className="rounded-xl bg-red-50 border border-red-200 p-3 text-red-700">
          <span className="font-semibold">
            Your leave in Google Calendar is not up to date{leave.last_attempt_at && ` (tried ${whenLabel(leave.last_attempt_at)})`}.
          </span>{" "}
          {SYNC_ERRORS[leave.last_error_code]} {leave.recovery_action && RECOVERY[leave.recovery_action]}
        </p>
      ) : (
        leave.recovery_action === "turn_on_collection" && (
          <p>Calendar Meetings is switched off, so your leave is not written either. {RECOVERY.turn_on_collection}</p>
        )
      )}
    </div>
  );
};
