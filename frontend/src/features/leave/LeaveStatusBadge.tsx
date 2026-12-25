import React from "react";
import { LEAVE_STATUS_LABELS } from "../../shared/leave";
import type { LeaveRequestStatus } from "../../shared/types";

const colour = (status: LeaveRequestStatus) =>
  status === "approved"
    ? "bg-emerald-50 text-emerald-800 border-emerald-200"
    : status === "rejected"
    ? "bg-red-50 text-[#E91D27] border-red-200"
    : status === "withdrawn" || status === "cancelled"
    ? "bg-neutral-100 text-neutral-600 border-neutral-200"
    : "bg-amber-50 text-amber-800 border-amber-200";

export const LeaveStatusBadge: React.FC<{ status: LeaveRequestStatus }> = ({ status }) => (
  <span className={`inline-block whitespace-nowrap rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${colour(status)}`}>
    {LEAVE_STATUS_LABELS[status]}
  </span>
);
