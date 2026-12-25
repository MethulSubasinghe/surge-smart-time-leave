import React from "react";
import type { ProjectHours } from "../types";

// Planned next to actual, per project: used by My timesheet and Approvals. Actual hours include overtime.
export const PlannedHoursTable: React.FC<{ projects: ProjectHours[]; withOvertime: boolean }> = ({ projects, withOvertime }) => (
  <table className="w-full text-xs">
    <thead>
      <tr className="text-neutral-500">
        <th scope="col" className="text-left font-semibold px-4 py-2">Project</th>
        <th scope="col" className="text-right font-semibold px-4 py-2">Planned</th>
        <th scope="col" className="text-right font-semibold px-4 py-2">{withOvertime ? "Actual (with overtime)" : "Actual"}</th>
        <th scope="col" className="text-left font-semibold px-4 py-2 w-1/2">Reason for the difference</th>
      </tr>
    </thead>
    <tbody>
      {projects.map((p) => (
        <tr key={p.project_id} className="border-t border-neutral-100 align-top">
          <th scope="row" className="text-left font-semibold px-4 py-2 text-[#171717]">{p.name}</th>
          <td className="px-4 py-2 text-right tabular-nums">
            {p.allocated_hours === null ? <span className="text-neutral-500">not set</span> : `${p.allocated_hours}h`}
          </td>
          <td className="px-4 py-2 text-right tabular-nums font-semibold text-[#171717]">{p.actual_hours}h</td>
          <td className="px-4 py-2 text-neutral-700 whitespace-pre-wrap break-words">{p.variance_reason ?? "–"}</td>
        </tr>
      ))}
    </tbody>
  </table>
);
