import React, { useEffect, useState } from "react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { WeekPicker } from "../../shared/components/WeekPicker";
import { addDays, dateRange, saturdayOf, todayInColombo } from "../../shared/dates";
import { buttonClass, inputClass, labelClass, smallButton } from "../settings/SettingsCard";

export const tableClass = "w-full text-xs";
export const headClass = "bg-[#F7F7F8] text-left text-[11px] uppercase tracking-wider text-neutral-500";
export const numberCell = "px-2 sm:px-4 py-3 text-right tabular-nums whitespace-nowrap";
// The names stay in view while a narrow screen scrolls the figures.
export const nameCell = "sticky left-0 bg-white px-2 sm:px-4 py-3 text-left font-semibold text-[#171717] min-w-24 sm:min-w-40";

export const NotSet = () => <span className="text-neutral-500">Not set</span>;

export const ApprovedHours: React.FC<{ work: { approved_hours: number; approved_overtime_hours: number } }> = ({ work }) => (
  <>
    {work.approved_hours}h
    {work.approved_overtime_hours > 0 && (
      <span className="block text-[10px] font-normal text-neutral-500">{work.approved_overtime_hours}h of it overtime</span>
    )}
  </>
);

/** Loads one report. The answer to an earlier question is never returned for the present one. */
export function useReport<T>(path: string | null) {
  const [attempt, setAttempt] = useState(0);
  const [answer, setAnswer] = useState<{ key: string; data: T | null; error: string | null } | null>(null);
  const key = `${attempt} ${path}`;

  useEffect(() => {
    if (!path) return;
    let live = true;
    apiRequest<T>(path)
      .then((data) => live && setAnswer({ key, data, error: null }))
      .catch((err) => {
        if (live) setAnswer({ key, data: null, error: err instanceof ApiError ? err.detail : "Unable to load the figures." });
      });
    return () => {
      live = false;
    };
  }, [path, key]);

  const current = path && answer?.key === key ? answer : null;
  return { data: current?.data ?? null, error: current?.error ?? null, retry: () => setAttempt((n) => n + 1) };
}

export const ReportStatus: React.FC<{ error: string | null; retry: () => void }> = ({ error, retry }) =>
  error ? (
    <div role="alert" className="rounded-xl bg-red-50 border border-red-200 p-3 text-xs text-[#E91D27] flex flex-wrap items-center justify-between gap-3">
      <span>{error}</span>
      <button type="button" onClick={retry} className={smallButton}>Try again</button>
    </div>
  ) : (
    <p role="status" className="text-xs text-neutral-500">Loading...</p>
  );

/** One or more whole weeks, counted from the week shown or back from it. */
export const WeeksFilter: React.FC<{
  week: string;
  weeks: number;
  choices: number[];
  back?: boolean;
  onChange: (week: string, weeks: number) => void;
}> = ({ week, weeks, choices, back = false, onChange }) => {
  const { start, end } = wholeWeeks(week, weeks, back);
  return (
    <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
      <fieldset className="min-w-0">
        <legend className="sr-only">Week</legend>
        <WeekPicker weekStart={week} onChange={(w) => onChange(w, weeks)} allowFuture />
      </fieldset>
      <label className={labelClass}>
        {back ? "Number of weeks, up to this one" : "Number of weeks, from this one"}
        <select value={weeks} onChange={(e) => onChange(week, Number(e.target.value))} className={inputClass}>
          {choices.map((n) => (
            <option key={n} value={n}>{n}</option>
          ))}
        </select>
      </label>
      {weeks > 1 && <p className="text-xs text-neutral-500 pb-2">{dateRange(start, end)}</p>}
    </div>
  );
};

export const wholeWeeks = (week: string, weeks: number, back = false) => {
  const start = back ? addDays(week, -7 * (weeks - 1)) : week;
  return { start, end: addDays(start, 7 * weeks - 1) };
};
console.assert(
  Object.values(wholeWeeks("2026-12-26", 4, true)).join() === "2026-12-05,2027-01-01" &&
    Object.values(wholeWeeks("2026-12-26", 2)).join() === "2026-12-26,2027-01-08",
  "wholeWeeks must start on a Saturday and end on a Friday"
);

export interface Period {
  start: string;
  end: string;
}

export const lastFourWeeks = (): Period => {
  const saturday = saturdayOf(todayInColombo());
  return { start: addDays(saturday, -28), end: addDays(saturday, -1) };
};

/** Any two dates. Every change calls onEdit, so that no figures stay on screen beside dates they are not for. */
export const PeriodForm: React.FC<{
  initial: Period;
  onShow: (period: Period) => void;
  onEdit: () => void;
  children?: React.ReactNode;
}> = ({ initial, onShow, onEdit, children }) => {
  const [draft, setDraft] = useState(initial);
  const edit = (change: Partial<Period>) => {
    setDraft({ ...draft, ...change });
    onEdit();
  };
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        onShow(draft);
      }}
      className="flex flex-wrap items-end gap-3"
    >
      <label className={labelClass}>
        From
        <input type="date" required value={draft.start} onChange={(e) => edit({ start: e.target.value })} className={inputClass} />
      </label>
      <label className={labelClass}>
        To (inclusive)
        <input type="date" required min={draft.start} value={draft.end} onChange={(e) => edit({ end: e.target.value })} className={inputClass} />
      </label>
      {children}
      <button type="submit" className={buttonClass}>Show</button>
    </form>
  );
};

export const PressShow = () => <p className="text-xs text-neutral-500">Press Show to see the figures for this choice.</p>;
