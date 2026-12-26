import React, { useState } from "react";
import { apiDownload } from "../../shared/api/client";
import { dateRange } from "../../shared/dates";
import type { DepartmentSummary, ExportSummary } from "../../shared/types";
import { buttonClass, inputClass, labelClass, SettingsCard } from "../settings/SettingsCard";
import { useCardAction } from "../settings/useCardAction";
import { lastFourWeeks, type Period, PeriodForm, PressShow, ReportStatus, useReport } from "./report";

export const ExportView: React.FC = () => {
  const [initial] = useState(lastFourWeeks);
  const [period, setPeriod] = useState<Period | null>(initial);
  const [department, setDepartment] = useState("");
  const { busy, error, notice, setError, setNotice, run } = useCardAction();
  const departments = useReport<DepartmentSummary[]>("/api/departments");
  // The summary and the file use the same filter. A change clears it, so the file always matches the summary shown.
  const filter = period && new URLSearchParams({ ...period, ...(department && { department_code: department }) });
  const summary = useReport<ExportSummary>(filter && `/api/reports/export/summary?${filter}`);
  const s = summary.data;

  const edited = () => {
    setPeriod(null);
    setError(null);
    setNotice(null);
  };

  return (
    <SettingsCard
      id="export"
      title="Export approved time and leave"
      help={
        <>
          Only time with final approval and approved leave are in the file
          {s && `, and all dates are in the ${s.time_zone} time zone`}. Leave hours are those charged when the leave was
          decided, so they can differ from the other reports after someone&apos;s weekly hours change.
        </>
      }
      error={error}
      notice={notice}
      focusNotice
    >
      <PeriodForm
        initial={initial}
        onEdit={edited}
        onShow={(p) => {
          setPeriod(p);
          summary.retry(); // Show also refreshes the same period
        }}
      >
        <label className={labelClass}>
          Department
          <select
            value={department}
            onChange={(e) => {
              setDepartment(e.target.value);
              edited();
            }}
            className={inputClass}
          >
            <option value="">All departments</option>
            {departments.data?.map((d) => (
              <option key={d.code} value={d.code}>{d.name}</option>
            ))}
          </select>
        </label>
      </PeriodForm>
      {departments.error && <ReportStatus error={departments.error} retry={departments.retry} />}

      {!period ? (
        <PressShow />
      ) : !s ? (
        <ReportStatus error={summary.error} retry={summary.retry} />
      ) : (
        <section aria-label="Summary" className="rounded-xl border border-neutral-200 p-4 space-y-3 text-xs">
          <h3 className="font-bold text-[#171717]">
            {dateRange(period.start, period.end)},{" "}
            {departments.data?.find((d) => d.code === department)?.name ?? "all departments"}
          </h3>
          <dl className="grid grid-cols-[1fr_auto] gap-x-6 gap-y-1.5 max-w-sm tabular-nums">
            {(
              [
                ["Work", s.work_hours],
                ["Overtime", s.overtime_hours],
                ["Leave", s.leave_hours],
                ["Paid leave", s.paid_leave_hours, true],
                ["Unpaid leave", s.unpaid_leave_hours, true],
                ["Paid by exception", s.paid_exception_hours, true],
              ] as [string, number, boolean?][]
            ).map(([label, hours, partOfLeave]) => (
              <React.Fragment key={label}>
                <dt className={partOfLeave ? "pl-4 text-neutral-500" : "font-semibold text-neutral-700"}>{label}</dt>
                <dd className={`text-right ${partOfLeave ? "text-neutral-500" : "font-semibold text-[#171717]"}`}>{hours}h</dd>
              </React.Fragment>
            ))}
          </dl>
          {s.row_count === 0 ? (
            <p className="text-neutral-500">Nothing is approved in this period, so there is nothing to download.</p>
          ) : (
            <div className="flex flex-wrap items-center gap-3">
              <button
                type="button"
                disabled={busy}
                onClick={() =>
                  void run(
                    async () => {
                      const name = await apiDownload(`/api/reports/export?${filter}`);
                      summary.retry(); // something may have been approved since the summary was loaded
                      return `${name} was downloaded.`;
                    },
                    "The file could not be downloaded. Please try again."
                  )
                }
                className={buttonClass}
              >
                {busy ? "Preparing..." : "Download CSV"}
              </button>
              <span className="text-neutral-500">{s.row_count} {s.row_count === 1 ? "row" : "rows"}</span>
            </div>
          )}
        </section>
      )}
    </SettingsCard>
  );
};
