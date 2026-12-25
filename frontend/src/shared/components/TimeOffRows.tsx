import React from "react";
import type { TimeOff } from "../types";

const KINDS = [["leave", "Leave"], ["holiday", "Holiday"]] as const;
const isPartOfDay = (o: TimeOff) => !(o.start.startsWith("09:00") && o.end.startsWith("17:00"));

/** Read-only rows of a week table: hours off, which are not worked hours and in no total. Nothing without time off. */
export const TimeOffRows: React.FC<{ timeOff?: TimeOff[]; days: string[]; actionsColumn?: boolean }> = ({
  timeOff = [],
  days,
  actionsColumn = false,
}) => {
  if (timeOff.length === 0) return null;
  return (
    <tbody className="border-t border-neutral-200">
      <tr className="bg-neutral-50">
        <th scope="rowgroup" colSpan={days.length + (actionsColumn ? 2 : 1)} className="text-left px-4 py-2 font-bold text-[#171717]">
          Time off <span className="font-normal text-neutral-500">(not worked hours, not in the totals)</span>
        </th>
      </tr>
      {KINDS.filter(([kind]) => timeOff.some((o) => o.kind === kind)).map(([kind, label]) => (
        <tr key={kind} className="border-t border-neutral-100 text-neutral-600">
          <th scope="row" className="text-left px-4 py-2 font-semibold">{label}</th>
          {days.map((day) => (
            <td key={day} className="px-2 py-2 text-center align-top tabular-nums">
              {timeOff
                .filter((o) => o.kind === kind && o.day === day)
                .map((o) => (
                  <div key={o.start}>
                    {o.hours}h off
                    {isPartOfDay(o) && (
                      <span className="block text-[10px] text-neutral-500">
                        {o.start.slice(0, 5)}–{o.end.slice(0, 5)}
                      </span>
                    )}
                  </div>
                ))}
            </td>
          ))}
          {actionsColumn && <td />}
        </tr>
      ))}
    </tbody>
  );
};
