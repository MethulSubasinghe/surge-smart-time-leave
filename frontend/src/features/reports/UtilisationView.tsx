import React, { useState } from "react";
import { dateRange } from "../../shared/dates";
import type { UtilisationHours, UtilisationReport } from "../../shared/types";
import { SettingsCard } from "../settings/SettingsCard";
import { ApprovedHours, headClass, lastFourWeeks, nameCell, numberCell, type Period, PeriodForm, PressShow, ReportStatus, tableClass, useReport } from "./report";

// Up to 100% the track is 100%. Above it the track grows, so the bar stays in it and passes a mark at 100%.
const scaleOf = (rows: UtilisationHours[]) => {
  const highest = Math.max(0, ...rows.map((r) => r.utilisation_percent ?? 0));
  return highest > 100 ? Math.ceil(highest / 50) * 50 : 100;
};
const row = (utilisation_percent: number | null) => ({ utilisation_percent }) as UtilisationHours;
console.assert(
  scaleOf([row(null), row(100)]) === 100 && scaleOf([row(100.1)]) === 150 && scaleOf([]) === 100,
  "scaleOf must leave room past the 100% mark only when something is above it"
);

const Bar: React.FC<{ percent: number; scale: number }> = ({ percent, scale }) => (
  <div aria-hidden="true" className="relative h-3 min-w-32 rounded-sm bg-neutral-200">
    <div
      className={`h-full rounded-sm ${percent > 100 ? "bg-[#E91D27]" : "bg-neutral-600"}`}
      style={{ width: `${(percent / scale) * 100}%` }}
    />
    {scale > 100 && <div className="absolute -inset-y-1 w-0.5 bg-[#171717]" style={{ left: `${(100 / scale) * 100}%` }} />}
  </div>
);

const Percent: React.FC<{ percent: number | null }> = ({ percent }) =>
  percent === null ? (
    <span className="font-normal text-neutral-500">Not applicable</span>
  ) : (
    <>
      {percent}%
      {percent > 100 && <span className="block text-[10px] font-semibold text-[#C8141E]">above 100%</span>}
    </>
  );

const Breakdown: React.FC<{
  title: string;
  rows: (UtilisationHours & { key: string; name: string })[];
  ofEveryone?: boolean; // divided by the available hours of the whole organisation
}> = ({ title, rows, ofEveryone = false }) => {
  const scale = scaleOf(rows);
  return (
    <div className="space-y-2">
      <h3 className="text-xs font-bold text-[#171717]">{title}</h3>
      {rows.length === 0 ? (
        <p className="text-xs text-neutral-500">No approved or submitted hours in this period.</p>
      ) : (
        <div tabIndex={0} className="relative overflow-x-auto rounded-xl border border-neutral-200">
          <table aria-label={title} className={tableClass}>
            <thead className={headClass}>
              <tr>
                <th scope="col" className="sticky left-0 bg-[#F7F7F8] px-2 sm:px-4 py-3 font-semibold">Name</th>
                <th scope="col" className="px-2 sm:px-4 py-3 font-semibold text-right">
                  {ofEveryone ? "Share of everyone's available hours" : "Utilisation"}
                </th>
                <th scope="col" className="px-2 sm:px-4 py-3 font-semibold w-1/3 normal-case">
                  {scale > 100 ? `0% to ${scale}%, the line is 100%` : "0% to 100%"}
                </th>
                <th scope="col" className="px-2 sm:px-4 py-3 font-semibold text-right">Approved</th>
                <th scope="col" className="px-2 sm:px-4 py-3 font-semibold text-right">{ofEveryone ? "Available, everyone" : "Available"}</th>
                <th scope="col" className="px-2 sm:px-4 py-3 font-semibold text-right border-l border-neutral-200">Submitted, not counted</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-100">
              {rows.map((r) => (
                <tr key={r.key}>
                  <th scope="row" className={`${nameCell} max-w-52 break-words`}>{r.name}</th>
                  <td className={`${numberCell} font-bold text-[#171717]`}><Percent percent={r.utilisation_percent} /></td>
                  <td className="px-2 sm:px-4 py-3">
                    {r.utilisation_percent !== null && <Bar percent={r.utilisation_percent} scale={scale} />}
                  </td>
                  <td className={numberCell}><ApprovedHours work={r} /></td>
                  <td className={numberCell}>{r.available_hours}h</td>
                  <td className={`${numberCell} border-l border-neutral-200`}>{r.submitted_hours}h</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};

export const UtilisationView: React.FC = () => {
  const [initial] = useState(lastFourWeeks);
  const [period, setPeriod] = useState<Period | null>(initial);
  const { data, error, retry } = useReport<UtilisationReport>(
    period && `/api/reports/utilisation?${new URLSearchParams({ ...period })}`
  );

  return (
    <SettingsCard
      id="utilisation"
      title="Utilisation"
      help="How much of the available time became approved work. Past weeks use today's weekly hours of each person."
      error={null}
      notice={null}
      wide
    >
      <PeriodForm
        initial={initial}
        onEdit={() => setPeriod(null)}
        onShow={(p) => {
          setPeriod(p);
          retry(); // Show also refreshes the same period
        }}
      />
      {!period ? (
        <PressShow />
      ) : !data ? (
        <ReportStatus error={error} retry={retry} />
      ) : (
        <>
          <section aria-label="Whole organisation" className="rounded-xl border border-neutral-200 p-4 space-y-2">
            <p className="text-xs text-neutral-500">Whole organisation, {dateRange(period.start, period.end)}</p>
            <p className="font-display text-3xl font-extrabold text-[#171717] tabular-nums">
              <Percent percent={data.total.utilisation_percent} />
            </p>
            {data.total.utilisation_percent !== null && (
              <Bar percent={data.total.utilisation_percent} scale={scaleOf([data.total])} />
            )}
            <p className="text-xs text-neutral-700">
              {data.total.approved_hours}h approved ({data.total.approved_overtime_hours}h of it overtime) ÷{" "}
              {data.total.available_hours}h available. {data.total.submitted_hours}h submitted, not approved yet and not
              counted.
            </p>
          </section>
          <p className="rounded-xl bg-[#F7F7F8] p-4 text-xs text-neutral-700">{data.formula}</p>
          <Breakdown
            title="By department"
            rows={data.departments.map((d) => ({ ...d, key: d.department_code, name: d.department_name }))}
          />
          <Breakdown
            title="By project"
            ofEveryone
            rows={data.projects.map((p) => ({
              ...p,
              key: p.project_id ?? "internal",
              name: p.project_code ? `${p.project_name} (${p.project_code})` : p.project_name,
            }))}
          />
          <Breakdown title="By work type" ofEveryone rows={data.work_types.map((t) => ({ ...t, key: t.type, name: t.type }))} />
        </>
      )}
    </SettingsCard>
  );
};
