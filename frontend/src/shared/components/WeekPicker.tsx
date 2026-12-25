import React from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { addDays, DAY_MS, dateLabel, dayLabel, saturdayOf, todayInColombo } from "../dates";

interface WeekPickerProps {
  weekStart: string; // a Saturday
  onChange: (weekStart: string) => void;
  allowFuture?: boolean;
}

const arrowButton =
  "p-2 rounded-full border border-neutral-200 hover:border-[#171717] cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed";

export const WeekPicker: React.FC<WeekPickerProps> = ({ weekStart, onChange, allowFuture = false }) => {
  const currentWeek = saturdayOf(todayInColombo());
  const weeksAgo = Math.round((Date.parse(currentWeek) - Date.parse(weekStart)) / (7 * DAY_MS));
  const weekName =
    weeksAgo === 0
      ? "This week"
      : weeksAgo === 1
      ? "Last week"
      : weeksAgo === -1
      ? "Next week"
      : weeksAgo > 0
      ? `${weeksAgo} weeks ago`
      : `In ${-weeksAgo} weeks`;
  const friday = addDays(weekStart, 6);

  return (
    <div className="flex flex-wrap items-center gap-2">
      <button type="button" aria-label="Previous week" onClick={() => onChange(addDays(weekStart, -7))} className={arrowButton}>
        <ChevronLeft className="w-4 h-4" />
      </button>
      <div className="text-sm font-semibold text-[#171717] tabular-nums min-w-52 text-center" aria-live="polite">
        <div className="text-[11px] font-bold uppercase tracking-wider text-[#E91D27]">{weekName}</div>
        {dayLabel(weekStart)} – {dayLabel(friday)} {dateLabel(friday).replace(/^\d+ /, "")}
      </div>
      <button
        type="button"
        aria-label="Next week"
        disabled={!allowFuture && weekStart >= currentWeek}
        onClick={() => onChange(addDays(weekStart, 7))}
        className={arrowButton}
      >
        <ChevronRight className="w-4 h-4" />
      </button>
      {/* One jump each way: timesheets are often finished a week late, planning is done a week ahead. */}
      <button
        type="button"
        onClick={() => onChange(weeksAgo === 0 ? addDays(currentWeek, allowFuture ? 7 : -7) : currentWeek)}
        className="rounded-full border border-neutral-200 px-2.5 py-1 text-[11px] font-semibold text-neutral-700 hover:border-[#171717] hover:text-[#171717] transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
      >
        {weeksAgo !== 0 ? "Back to this week" : allowFuture ? "Go to next week" : "Go to last week"}
      </button>
    </div>
  );
};
