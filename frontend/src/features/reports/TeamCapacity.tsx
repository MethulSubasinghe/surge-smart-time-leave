import React, { useState } from "react";
import { addDays, dateRange, saturdayOf, todayInColombo } from "../../shared/dates";
import type { CapacityHours, CapacityReport, Project } from "../../shared/types";
import { inputClass, labelClass, SettingsCard } from "../settings/SettingsCard";
import { ApprovedHours, headClass, nameCell, numberCell, ReportStatus, tableClass, useReport, WeeksFilter, wholeWeeks } from "./report";

const HoursCells: React.FC<{ hours: CapacityHours }> = ({ hours: h }) => (
  <>
    <td className={numberCell}>{h.scheduled_hours}h</td>
    <td className={numberCell}>{h.holiday_hours}h</td>
    <td className={numberCell}>{h.leave_hours}h</td>
    <td className={`${numberCell} text-sm font-bold text-[#171717]`}>{h.available_hours}h</td>
    <td className={numberCell}>
      {h.pending_leave_hours > 0 ? (
        <span className="inline-block px-2 py-0.5 rounded border border-dashed border-amber-400 bg-amber-50 text-amber-800">
          {h.pending_leave_hours}h waiting
        </span>
      ) : (
        "0h"
      )}
    </td>
    <td className={`${numberCell} border-l border-neutral-200`}><ApprovedHours work={h} /></td>
    <td className={numberCell}>{h.submitted_hours}h</td>
  </>
);

export const TeamCapacity: React.FC<{ projects: Project[] | null }> = ({ projects }) => {
  const [week, setWeek] = useState(() => saturdayOf(todayInColombo()));
  const [weeks, setWeeks] = useState(1);
  const [projectId, setProjectId] = useState("");
  const { start, end } = wholeWeeks(week, weeks);
  const { data, error, retry } = useReport<CapacityReport>(
    `/api/reports/capacity?${new URLSearchParams({ start, end, ...(projectId && { project_id: projectId }) })}`
  );
  const weekStarts = [...new Set(data?.rows.map((r) => r.week_start))].sort();

  return (
    <SettingsCard
      id="team-capacity"
      title="Team capacity"
      help="Available = scheduled hours − public holidays − approved leave. Leave that still waits for a decision is shown, but not subtracted. Past weeks use today's weekly hours of each person."
      error={null}
      notice={null}
      wide
    >
      <WeeksFilter
        week={week}
        weeks={weeks}
        choices={[1, 2, 4]}
        onChange={(w, n) => {
          setWeek(w);
          setWeeks(n);
        }}
      />
      <label className={`${labelClass} max-w-72`}>
        Team
        <select value={projectId} onChange={(e) => setProjectId(e.target.value)} className={inputClass}>
          <option value="">Everyone in my team</option>
          {projects?.map((p) => (
            <option key={p.id} value={p.id}>{p.name} ({p.code})</option>
          ))}
        </select>
      </label>

      {!data ? (
        <ReportStatus error={error} retry={retry} />
      ) : data.rows.length === 0 ? (
        <p className="text-xs text-neutral-500">Nobody is in this team in this period.</p>
      ) : (
        <>
          {data.work_scope === "own_projects" && (
            <p className="text-xs text-neutral-700">
              Worked hours are only those on {projectId ? "this project" : "your projects"}. Hours on other work are not
              shown, so they can be lower than what a person worked.
            </p>
          )}
          {data.work_scope === "all" && projectId && (
            <p className="text-xs text-neutral-700">Worked hours are on all work of these people, not only this project.</p>
          )}
          <div tabIndex={0} className="relative overflow-x-auto rounded-xl border border-neutral-200">
            <table aria-label="Team capacity" className={tableClass}>
              <thead className={headClass}>
                <tr>
                  <th scope="col" className="sticky left-0 bg-[#F7F7F8] px-2 sm:px-4 py-3 font-semibold">Person</th>
                  <th scope="col" className="px-2 sm:px-4 py-3 font-semibold text-right">Scheduled</th>
                  <th scope="col" className="px-2 sm:px-4 py-3 font-semibold text-right">Holiday</th>
                  <th scope="col" className="px-2 sm:px-4 py-3 font-semibold text-right">Approved leave</th>
                  <th scope="col" className="px-2 sm:px-4 py-3 font-semibold text-right text-[#171717]">Available</th>
                  <th scope="col" className="px-2 sm:px-4 py-3 font-semibold text-right">Pending leave, not subtracted</th>
                  <th scope="col" className="px-2 sm:px-4 py-3 font-semibold text-right border-l border-neutral-200">Worked, approved</th>
                  <th scope="col" className="px-2 sm:px-4 py-3 font-semibold text-right">Worked, submitted and not approved yet</th>
                </tr>
              </thead>
              {weekStarts.map((weekStart) => (
                <tbody key={weekStart} className="divide-y divide-neutral-100 border-t border-neutral-200">
                  {weeks > 1 && (
                    <tr className="bg-neutral-50">
                      <th scope="rowgroup" colSpan={8} className="px-4 py-2 text-left font-bold text-[#171717]">
                        <span className="sticky left-4">{dateRange(weekStart, addDays(weekStart, 6))}</span>
                      </th>
                    </tr>
                  )}
                  {data.rows.filter((r) => r.week_start === weekStart).map((r) => (
                    <tr key={r.user_id}>
                      <th scope="row" className={nameCell}>{r.user_name}</th>
                      <HoursCells hours={r} />
                    </tr>
                  ))}
                </tbody>
              ))}
              <tfoot className="border-t-2 border-neutral-300 font-semibold">
                <tr>
                  <th scope="row" className={nameCell}>Total</th>
                  <HoursCells hours={data.totals} />
                </tr>
              </tfoot>
            </table>
          </div>
        </>
      )}
    </SettingsCard>
  );
};
