import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { dateLabel } from "../../shared/dates";
import { importCounts, RECOVERY, SYNC_ERRORS, whenLabel } from "../../shared/sources";
import type { CalendarImportResult, LiveCalendar, SourceInfo, SyncErrorCode } from "../../shared/types";
import { buttonClass, smallButton } from "../settings/SettingsCard";
import { LeaveInCalendar } from "./LeaveInCalendar";

type Action = "sync" | "disconnect" | "leave";
const FAILED: Record<Action, string> = { sync: "The sync failed.", disconnect: "Not disconnected.", leave: "" };

// Only connecting again helps.
const needsReconnect = (code: SyncErrorCode | null) => code === "google_access_ended" || code === "google_permission";

interface Props {
  live: LiveCalendar;
  enabled: boolean; // the person's Calendar Meetings switch
  connecting: "google" | "google_leave" | null;
  connectBlocked: boolean; // this or another tool is being connected
  connectError: { provider: string; text: string } | null;
  onConnect: (target: "google" | "google_leave") => void;
  onChanged: () => Promise<void>; // reads the sources again
}

/** The person's own live Google Calendar, inside the calendar source (US34). */
export const GoogleCalendar: React.FC<Props> = ({
  live, enabled, connecting, connectBlocked, connectError, onConnect, onChanged,
}) => {
  const [busy, setBusy] = useState<Action | null>(null);
  const [asking, setAsking] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<{ kind: Action; text: string } | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    // The pressed button can be gone now, which would lose the keyboard focus.
    if (!busy && (notice || error) && document.activeElement === document.body) heading.current?.focus();
  }, [busy, notice, error]);

  const run = async (kind: Action, action: () => Promise<string>) => {
    if (busy) return;
    setBusy(kind);
    setNotice(null);
    setError(null);
    let done: string | null = null;
    let failed: string | null = null;
    try {
      done = await action();
    } catch (err) {
      failed =
        err instanceof ApiError
          ? err.detail
          : kind === "leave"
          ? "The connection to this app was lost, so this may or may not have worked. Check the switch below."
          : "The connection to this app was lost. Try again.";
    }
    await onChanged(); // first, so that the result never stands next to the old state
    setNotice(done);
    setError(failed ? { kind, text: failed } : null);
    setAsking(false);
    setBusy(null);
  };

  const sync = () =>
    run("sync", async () => {
      const r = await apiRequest<CalendarImportResult>("/api/integrations/google/sync", { method: "POST" });
      return `Google Calendar synced: ${importCounts(r, true)}`;
    });

  const disconnect = () =>
    run("disconnect", async () => {
      await apiRequest<unknown>("/api/integrations/google/connection", { method: "DELETE" });
      return "Google Calendar disconnected. Your collected activity and timesheet lines are still here.";
    });

  const leaveOff = () =>
    run("leave", async () => {
      const sources = await apiRequest<SourceInfo[]>("/api/integrations/google/leave-events", { method: "DELETE" });
      const now = sources.find((s) => s.source === "calendar")?.live_calendar;
      if (now?.leave.requests.length) return "Switched off. Some entries still wait to be removed.";
      // Without a finished sync the app never looked at what is in the calendar.
      return now?.connected && now.leave.last_sync_at
        ? "Switched off. Your leave is no longer shown in Google Calendar."
        : "Switched off.";
    });

  // Not recovery_action: with collection off that says to switch it on.
  const reconnect = needsReconnect(live.last_error_code);
  const connectAgain = reconnect || needsReconnect(live.leave.last_error_code);
  const freshSyncError = error?.kind === "sync";
  const canUse = live.available && enabled;

  return (
    <div role="group" aria-labelledby="google-calendar-title" className="mt-2 rounded-xl border border-neutral-200 p-3 space-y-2 text-neutral-600">
      <h3 ref={heading} tabIndex={-1} id="google-calendar-title" className="font-semibold text-[#171717]">
        Google Calendar {live.connected && !reconnect && <span className="font-normal text-emerald-700">(connected)</span>}
      </h3>
      <p>
        Keeps only meetings with other guests, this week and the four before it ({dateLabel(live.period_start)} to{" "}
        {dateLabel(live.period_end)}). Other entries are looked at but not stored. It never reads the guest list.
      </p>
      {live.connected && (
        <p>
          <span className="font-semibold">Last sync:</span> {live.last_sync_at ? whenLabel(live.last_sync_at) : "not yet"}.
          {canUse && !reconnect && " My timesheet also syncs when you open it, at most every 15 minutes."}
        </p>
      )}
      {!live.available && (
        <p>Google Calendar is not set up in this app yet. You can still import a calendar file on My timesheet.</p>
      )}
      {live.available && !enabled && (
        <p>Calendar Meetings is switched off, so nothing is read. Switch it on to connect or sync.</p>
      )}
      {/* The answer to the sync just pressed replaces the saved failure, which can be an older one. */}
      {live.connected && live.last_error_code && !freshSyncError && (
        <p role="alert" className="rounded-xl bg-red-50 border border-red-200 p-3 text-red-700">
          <span className="font-semibold">
            The last sync failed{live.last_attempt_at && ` (${whenLabel(live.last_attempt_at)})`}.
          </span>{" "}
          {SYNC_ERRORS[live.last_error_code]} Nothing was changed.{" "}
          {enabled && live.recovery_action && RECOVERY[live.recovery_action]}
        </p>
      )}
      {canUse && live.connected && connectAgain && (
        <p>
          After you connect again, meetings deleted in Google meanwhile disappear from your suggestions. If you choose a
          different Google account, the unconfirmed meetings of the old one are withdrawn too, and leave entries already in the old one stay there.
          Confirmed lines always stay.
        </p>
      )}
      {error && (
        <p role="alert" className="rounded-xl bg-red-50 border border-red-200 p-3 text-red-700">
          <span className="font-semibold">{FAILED[error.kind]}</span> {error.text}
        </p>
      )}
      {connectError?.provider === "google" && (
        <p role="alert" className="rounded-xl bg-red-50 border border-red-200 p-3 text-red-700">{connectError.text}</p>
      )}
      {notice && (
        <p role="status" className="rounded-xl bg-emerald-50 border border-emerald-200 p-3 text-emerald-800">{notice}</p>
      )}
      {(canUse || live.connected) && (
        <div className="flex flex-wrap items-center gap-2">
          {canUse && (!live.connected || connectAgain) && (
            <button type="button" aria-disabled={connectBlocked} onClick={() => onConnect("google")} className={`${buttonClass} aria-disabled:opacity-50`}>
              {connecting === "google" ? "Connecting Google Calendar..." : live.connected ? "Connect again" : "Connect Google Calendar"}
            </button>
          )}
          {canUse && live.connected && !reconnect && (
            <button type="button" aria-disabled={busy !== null} onClick={() => void sync()} className={`${buttonClass} aria-disabled:opacity-50`}>
              {busy === "sync" ? "Syncing..." : "Sync now"}
            </button>
          )}
          {live.connected && (
            <button type="button" aria-disabled={busy !== null} onClick={() => !busy && setAsking(true)} className={smallButton}>
              Disconnect
            </button>
          )}
        </div>
      )}
      {live.connected && (
        <p className="text-neutral-500">
          Switching Calendar Meetings off only pauses reading{live.leave.enabled && " and writing your leave"} and keeps the
          connection; Disconnect removes the connection.
        </p>
      )}
      {live.connected && (
        <LeaveInCalendar
          leave={live.leave}
          canSwitchOn={canUse}
          switching={connecting === "google_leave" ? "on" : busy === "leave" ? "off" : null}
          blocked={connectBlocked || busy !== null}
          error={connectError?.provider === "google_leave" ? connectError.text : null}
          onSwitch={(on) => (on ? onConnect("google_leave") : void leaveOff())}
        />
      )}
      {asking && (
        <DisconnectDialog leave={live.leave} busy={busy !== null} onConfirm={() => void disconnect()} onClose={() => setAsking(false)} />
      )}
    </div>
  );
};

const DisconnectDialog: React.FC<{
  leave: LiveCalendar["leave"];
  busy: boolean;
  onConfirm: () => void;
  onClose: () => void;
}> = ({ leave, busy, onConfirm, onClose }) => {
  const dialog = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);
  return (
    <dialog
      ref={dialog}
      aria-labelledby="disconnect-title"
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onClose();
      }}
      className="m-auto bg-white rounded-2xl border border-neutral-200 max-w-md w-[calc(100%-2rem)] p-6 shadow-xl backdrop:bg-black/40 text-xs text-neutral-700"
    >
      <h2 id="disconnect-title" className="font-display text-lg font-bold text-[#171717]">Disconnect Google Calendar?</h2>
      <p className="mt-3">
        This app stops reading your calendar, deletes its saved access here and asks Google to end it. The activity
        already collected and your timesheet lines stay.
      </p>
      {leave.enabled ? (
        <p className="mt-3 font-semibold text-[#171717]">
          Leave entries already written stay in your Google Calendar. To remove them, first switch off "Show my approved
          leave in Google Calendar".
        </p>
      ) : (
        leave.requests.length > 0 && (
          <p className="mt-3 font-semibold text-[#171717]">
            Leave entries that still wait to be removed stay in your Google Calendar. This app can no longer remove them
            after you disconnect.
          </p>
        )
      )}
      <div className="mt-4 flex flex-wrap items-center justify-end gap-2">
        <button type="button" disabled={busy} onClick={onClose} className={smallButton}>Keep connected</button>
        <button type="button" disabled={busy} onClick={onConfirm} className={buttonClass}>
          {busy ? "Disconnecting..." : "Disconnect"}
        </button>
      </div>
    </dialog>
  );
};
