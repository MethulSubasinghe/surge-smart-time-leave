import React, { useState } from "react";
import { dateLabel, saturdayOf, todayInColombo } from "../../shared/dates";
import type { PlannedActualReport, Project } from "../../shared/types";
import { inputClass, labelClass, SettingsCard } from "../settings/SettingsCard";
import { ApprovedHours, headClass, nameCell, NotSet, numberCell, ReportStatus, tableClass, useReport, WeeksFilter, wholeWeeks } from "./report";

const signed = (hours: number) => `${hours > 0 ? "+" : hours < 0 ? "−" : ""}${Math.abs(hours)}h`;

export const PlannedVsActual: React.FC<{ projects: Project[] | null }> = ({ projects }) => {
  const [chosenId, setChosenId] = useState("");
  const [week, setWeek] = useState(() => saturdayOf(todayInColombo()));
  const [weeks, setWeeks] = useState(4);
  const projectId = chosenId || projects?.[0]?.id;
  const { data, error, retry } = useReport<PlannedActualReport>(
    projectId
      ? `/api/reports/planned-vs-actual?${new URLSearchParams({ project_id: projectId, ...wholeWeeks(week, weeks, true) })}`
      : null
  );
  const totals = data?.totals;

  return (
    <SettingsCard
      id="planned-vs-actual"
      title="Planned vs actual"
      help="Difference = approved − planned. Approved hours include overtime. Submitted hours still wait for final approval and are not in the difference. Leave is not project work, so it is not counted here."
      error={null}
      notice={null}
      wide
    >
      <label className={`${labelClass} max-w-72`}>
        Project
        <select value={projectId ?? ""} disabled={!projects?.length} onChange={(e) => setChosenId(e.target.value)} className={inputClass}>
          {projects?.map((p) => (
            <option key={p.id} value={p.id}>{p.name} ({p.code}){p.status === "closed" && ", closed"}</option>
          ))}
        </select>
      </label>
      {/* 52 weeks is the longest that fits in the 366 days the server allows. */}
      <WeeksFilter
        week={week}
        weeks={weeks}
        choices={[1, 4, 8, 13, 26, 52]}
        back
        onChange={(w, n) => {
          setWeek(w);
          setWeeks(n);
        }}
      />

      {/* Without a project list the page above says why. */}
      {!projects ? null : projects.length === 0 ? (
        <p className="text-xs text-neutral-500">You have no active or closed projects.</p>
      ) : !data || !totals ? (
        <ReportStatus error={error} retry={retry} />
      ) : data.rows.length === 0 ? (
        <p className="text-xs text-neutral-500">Nobody was on this project in this period, and no hours were planned or worked.</p>
      ) : (
        <>
          <div tabIndex={0} className="relative overflow-x-auto rounded-xl border border-neutral-200">
            <table aria-label="Planned vs actual" className={tableClass}>
              <thead className={headClass}>
                <tr>
                  <th scope="col" className="sticky left-0 bg-[#F7F7F8] px-2 sm:px-4 py-3 font-semibold">Person</th>
                  <th scope="col" className="px-2 sm:px-4 py-3 font-semibold">Week from</th>
                  <th scope="col" className="px-2 sm:px-4 py-3 font-semibold text-right">Planned</th>
                  <th scope="col" className="px-2 sm:px-4 py-3 font-semibold text-right">Approved</th>
                  <th scope="col" className="px-2 sm:px-4 py-3 font-semibold text-right">Difference</th>
                  <th scope="col" className="px-2 sm:px-4 py-3 font-semibold w-1/3">Reason for the difference</th>
                  <th scope="col" className="px-2 sm:px-4 py-3 font-semibold text-right border-l border-neutral-200">Submitted, not approved yet</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-neutral-100">
                {data.rows.map((r) => (
                  <tr key={r.user_id + r.week_start}>
                    <th scope="row" className={nameCell}>{r.user_name}</th>
                    <td className="px-2 sm:px-4 py-3 whitespace-nowrap">{dateLabel(r.week_start)}</td>
                    <td className={numberCell}>{r.planned_hours === null ? <NotSet /> : `${r.planned_hours}h`}</td>
                    <td className={numberCell}><ApprovedHours work={r} /></td>
                    <td className={numberCell}>{r.difference_hours === null ? <NotSet /> : signed(r.difference_hours)}</td>
                    <td className="px-2 sm:px-4 py-3 min-w-52 text-neutral-700 whitespace-pre-wrap break-words">{r.variance_reason ?? "–"}</td>
                    <td className={`${numberCell} border-l border-neutral-200`}>{r.submitted_hours}h</td>
                  </tr>
                ))}
              </tbody>
              <tfoot className="border-t-2 border-neutral-300 font-semibold">
                <tr>
                  <th scope="row" className={nameCell}>Total</th>
                  <td />
                  <td className={numberCell}>{totals.planned_hours === null ? <NotSet /> : `${totals.planned_hours}h`}</td>
                  <td className={numberCell}><ApprovedHours work={totals} /></td>
                  <td className={numberCell}>{totals.difference_hours === null ? <NotSet /> : signed(totals.difference_hours)}</td>
                  <td />
                  <td className={`${numberCell} border-l border-neutral-200`}>{totals.submitted_hours}h</td>
                </tr>
              </tfoot>
            </table>
          </div>
          <p className="text-xs text-neutral-700">
            Approved hours in weeks without a plan: <strong>{totals.approved_without_plan_hours}h</strong>. They are in the
            approved total but not in the difference.
          </p>
        </>
      )}
    </SettingsCard>
  );
};
