import React, { useEffect, useRef, useState } from "react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { withReadableDates } from "../../shared/dates";
import { LEAVE_PART_LABELS, LEAVE_STATUS_LABELS, leavePeriod, paidSplit } from "../../shared/leave";
import type { LeavePart, LeavePreview, LeaveRequest, LeaveType } from "../../shared/types";
import { buttonClass, inputClass, labelClass, SettingsCard, smallButton } from "../settings/SettingsCard";
import { useCardAction } from "../settings/useCardAction";
import { DescribeLeave } from "./DescribeLeave";
import { LeaveFiguresView } from "./LeaveFiguresView";

const EMPTY = {
  type_id: "",
  start_date: "",
  end_date: "",
  part: "full" as LeavePart,
  start_time: "",
  end_time: "",
  reason: "",
};
export type LeaveForm = typeof EMPTY;

const PREVIEW_DELAY_MS = 400;

/** What the preview and the request share, or null while something is missing. */
const toPayload = (f: LeaveForm) => {
  const part = f.start_date === f.end_date ? f.part : "full"; // parts are for a single day
  // A year that is still being typed reads as 0002.
  if (!f.type_id || f.start_date < "2000-01-01" || f.end_date < "2000-01-01") return null;
  if (part === "custom" && !(f.start_time && f.end_time)) return null;
  return {
    type_id: f.type_id,
    start_date: f.start_date,
    end_date: f.end_date,
    part,
    ...(part === "custom" && { start_time: f.start_time, end_time: f.end_time }),
  };
};

interface Props {
  types: LeaveType[];
  weekly: number;
  version: number;
  onChanged: () => void;
}

export const LeaveRequestForm: React.FC<Props> = ({ types, weekly, version, onChanged }) => {
  const { busy, error, notice, setError, setNotice, run } = useCardAction();
  const [values, setValues] = useState<LeaveForm>(EMPTY);
  // Someone with one possible type does not have to choose it.
  const form = types.length === 1 ? { ...values, type_id: types[0].id } : values;
  const [sentCount, setSentCount] = useState(0); // empties the description after each sent request
  const [attempt, setAttempt] = useState(0);
  const [answer, setAnswer] = useState<{
    key: string;
    preview?: LeavePreview;
    refusal?: string;
    canRetry?: boolean;
  } | null>(null);

  const payload = toPayload(form);
  const body = payload && JSON.stringify(payload);
  // An answer counts only for exactly this form, and only until something else on the page changed.
  const key = `${version}/${attempt}/${body}`;
  const current = body && answer?.key === key ? answer : null;

  useEffect(() => {
    if (!body) return;
    let live = true;
    const timer = window.setTimeout(async () => {
      try {
        const preview = await apiRequest<LeavePreview>("/api/leave/preview", { method: "POST", body });
        if (live) setAnswer({ key, preview });
      } catch (err) {
        if (!live) return;
        const refused = err instanceof ApiError && err.status < 500;
        setAnswer({
          key,
          refusal: refused ? withReadableDates(err.detail) : "The hours could not be calculated.",
          canRetry: !refused,
        });
      }
    }, PREVIEW_DELAY_MS);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [body, key]);

  const change = (changes: Partial<LeaveForm>) => {
    // On the newest values: an answer about the described leave can land after more was typed.
    setValues((v) => ({ ...v, ...changes }));
    setError(null);
    setNotice(null);
  };

  // One id per content sent, so a double click or a retry after a lost answer can only create one request.
  const sent = useRef<{ content: string; id: string } | null>(null);

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || !payload || !current?.preview) return;
    const content = JSON.stringify({ ...payload, reason: form.reason.trim() });
    if (sent.current?.content !== content) sent.current = { content, id: crypto.randomUUID() };
    const { id } = sent.current;
    void run(async () => {
      try {
        const saved = await apiRequest<LeaveRequest>("/api/leave/requests", {
          method: "POST",
          body: JSON.stringify({ ...payload, reason: form.reason.trim(), client_request_id: id }),
        });
        sent.current = null;
        if (saved.status !== "pending") {
          // An earlier try did arrive and was closed since; the next click makes a new request.
          throw new ApiError(
            409,
            `You already sent this request. Its status is: ${LEAVE_STATUS_LABELS[saved.status]}. Send again to make a new one.`
          );
        }
        setValues(EMPTY);
        setSentCount((n) => n + 1);
        return `Your request for ${leavePeriod(saved)} was sent to ${saved.approver_name}: ${saved.total_hours}h, ${paidSplit(saved)}.`;
      } catch (err) {
        // A refusal saved nothing. After a lost answer or a server error the id stays for the retry.
        if (err instanceof ApiError && err.status < 500) sent.current = null;
        throw err;
      } finally {
        onChanged();
      }
    }, "We could not confirm that your request arrived. Look for it in My requests. If it is not there, send it again.");
  };

  const singleDay = form.start_date !== "" && form.start_date === form.end_date;

  return (
    <SettingsCard
      id="request-leave"
      title="Request leave"
      help="Fill in the form to see what the leave costs before you send it."
      error={null}
      notice={null}
      wide
    >
      <DescribeLeave key={sentCount} types={types} disabled={busy} onUnderstood={change} />
      <form onSubmit={submit}>
        <fieldset disabled={busy} className="min-w-0 space-y-4">
          <legend className="sr-only">Leave request</legend>
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            <div className="space-y-3">
              <label className={labelClass}>
                Type of leave
                <select
                  required
                  value={form.type_id}
                  onChange={(e) => change({ type_id: e.target.value })}
                  className={inputClass}
                >
                  <option value="" disabled>Choose a type</option>
                  {types.map((t) => (
                    <option key={t.id} value={t.id}>{t.name}</option>
                  ))}
                </select>
              </label>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <label className={labelClass}>
                  First day
                  <input
                    type="date"
                    required
                    max="2100-12-31"
                    value={form.start_date}
                    onChange={(e) => {
                      const start_date = e.target.value;
                      // The last day follows until the person sets their own.
                      const follows = form.end_date === "" || form.end_date === form.start_date;
                      change({ start_date, ...(follows && { end_date: start_date }) });
                    }}
                    className={inputClass}
                  />
                </label>
                <label className={labelClass}>
                  Last day
                  <input
                    type="date"
                    required
                    max="2100-12-31"
                    value={form.end_date}
                    onChange={(e) => change({ end_date: e.target.value })}
                    className={inputClass}
                  />
                </label>
              </div>
              {singleDay && (
                <label className={labelClass}>
                  Part of the day
                  <select
                    value={form.part}
                    onChange={(e) => change({ part: e.target.value as LeavePart })}
                    className={inputClass}
                  >
                    {Object.entries(LEAVE_PART_LABELS).map(([part, label]) => (
                      <option key={part} value={part}>{label}</option>
                    ))}
                  </select>
                </label>
              )}
              {singleDay && form.part === "custom" && (
                <div className="grid grid-cols-2 gap-3">
                  <label className={labelClass}>
                    From
                    <input
                      type="time"
                      required
                      value={form.start_time}
                      onChange={(e) => change({ start_time: e.target.value })}
                      className={inputClass}
                    />
                  </label>
                  <label className={labelClass}>
                    To
                    <input
                      type="time"
                      required
                      value={form.end_time}
                      onChange={(e) => change({ end_time: e.target.value })}
                      className={inputClass}
                    />
                  </label>
                  <p className="col-span-2 text-xs text-neutral-500">
                    Only time between 09:00 and 17:00 counts, without the lunch break.
                  </p>
                </div>
              )}
              <label className={labelClass}>
                Reason (optional)
                <textarea
                  rows={2}
                  maxLength={500}
                  value={form.reason}
                  onChange={(e) => change({ reason: e.target.value })}
                  className={inputClass}
                />
                <span className="block font-normal text-neutral-500 mt-1">
                  Private: besides you, only your approver can read it.
                </span>
              </label>
            </div>

            <div aria-live="polite" className="rounded-xl bg-[#F7F7F8] border border-neutral-200 p-4 text-xs text-neutral-700">
              <h3 className="font-bold text-[#171717] mb-2">What this leave costs</h3>
              {!body ? (
                <p className="text-neutral-500">Choose a type and dates to see the hours.</p>
              ) : !current ? (
                <p className="text-neutral-500">Calculating...</p>
              ) : current.preview ? (
                <div className="space-y-2">
                  <LeaveFiguresView figures={current.preview} weekly={weekly} />
                  <p>{current.preview.approver_name} will decide this request.</p>
                </div>
              ) : (
                <div className="space-y-2">
                  <p className="text-[#E91D27]">{current.refusal}</p>
                  {current.canRetry && (
                    <button type="button" onClick={() => setAttempt(attempt + 1)} className={smallButton}>
                      Try again
                    </button>
                  )}
                </div>
              )}
            </div>
          </div>

          <button type="submit" disabled={!current?.preview} className={buttonClass}>
            {busy ? "Sending..." : "Send request"}
          </button>
        </fieldset>
      </form>
      {error && (
        <div role="alert" className="rounded-xl bg-red-50 border border-red-200 p-3 text-xs text-[#E91D27]">
          {withReadableDates(error)}
        </div>
      )}
      {notice && (
        <div role="status" className="rounded-xl bg-emerald-50 border border-emerald-200 p-3 text-xs text-emerald-800">{notice}</div>
      )}
    </SettingsCard>
  );
};
