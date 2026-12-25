import React from "react";
import { dateRange, withReadableDates } from "../../shared/dates";
import { dayRuns, inDays, paidSplit } from "../../shared/leave";
import type { LeaveFigures } from "../../shared/types";

/** Hours, balance and warnings of a leave request. Days are shown only when the person's week is known. */
export const LeaveFiguresView: React.FC<{ figures: LeaveFigures; weekly?: number }> = ({ figures: f, weekly }) => {
  const hours = (h: number) => (weekly ? `${h}h (${inDays(h, weekly)})` : `${h}h`);
  const runs = dayRuns(f.days);
  const freeDays = f.days.filter((d) => d.hours === 0).length;

  return (
    <div className="space-y-2 text-xs text-neutral-700 tabular-nums">
      <p className="text-sm font-bold text-[#171717]">
        {hours(f.total_hours)}, {paidSplit(f)}
      </p>
      {(runs.length > 1 || f.days.length > 1) && (
        <ul className="space-y-0.5">
          {runs.map((r) => (
            <li key={r.start}>
              {dateRange(r.start, r.end)}: {r.hours}h{r.start !== r.end && " each working day"}, {paidSplit(r)}
            </li>
          ))}
          {freeDays > 0 && (
            <li className="text-neutral-500">
              {freeDays} {freeDays === 1 ? "day costs" : "days cost"} no hours (for example a weekend, a public holiday or other leave).
            </li>
          )}
        </ul>
      )}
      {f.balances.map((b) => (
        <p key={b.year}>
          Balance for {b.year}: {hours(b.before_hours)} before, <strong>{hours(b.after_hours)} after</strong>
        </p>
      ))}
      {f.warnings.length > 0 && (
        <ul aria-label="Warnings" className="rounded-xl bg-amber-50 border border-amber-200 px-3 py-2 text-amber-900 space-y-1">
          {f.warnings.map((w) => (
            <li key={w.message}>{withReadableDates(w.message)}</li>
          ))}
        </ul>
      )}
    </div>
  );
};
