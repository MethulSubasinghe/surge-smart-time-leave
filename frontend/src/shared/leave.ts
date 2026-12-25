import { dateRange } from "./dates";
import type { LeaveDay, LeavePart, LeavePolicy, LeaveRequestStatus } from "./types";

export const FULL_TIME_WEEK = 40; // allowances and per-request limits are stated for this week

// What one leave day costs this person: a fifth of their week, down to 0.25h, as day_limit does in the backend.
export const dayHours = (weeklyHours: number) => Math.floor((weeklyHours * 4) / 5) / 4;

export const inDays = (hours: number, weeklyHours: number) => {
  const days = Number((hours / (dayHours(weeklyHours) || weeklyHours / 5)).toFixed(2));
  return `${days} ${Math.abs(days) === 1 ? "day" : "days"}`;
};

export const LEAVE_STATUS_LABELS: Record<LeaveRequestStatus, string> = {
  pending: "Waiting for a decision",
  awaiting_signoff: "Waiting for sign-off",
  approved: "Approved",
  rejected: "Rejected",
  withdrawn: "Withdrawn",
  cancellation_requested: "Cancellation requested",
  cancelled: "Cancelled",
};

export const LEAVE_PART_LABELS: Record<LeavePart, string> = {
  full: "Full day",
  morning: "Morning",
  afternoon: "Afternoon",
  custom: "Other times",
};

// "Mon, 1 Mar 2027, 10:00 to 12:00"
export const leavePeriod = (l: { start_date: string; end_date: string; part: LeavePart; days: LeaveDay[] }) => {
  const { start_time: start, end_time: end } = l.days[0];
  const part =
    l.part === "full" ? "" : l.part === "custom" && start && end
      ? `, ${start.slice(0, 5)} to ${end.slice(0, 5)}`
      : `, ${LEAVE_PART_LABELS[l.part].toLowerCase()}`;
  return dateRange(l.start_date, l.end_date) + part;
};

export const paidSplit = (l: { paid_hours: number; unpaid_hours: number }) =>
  l.unpaid_hours === 0 ? "all paid" : l.paid_hours === 0 ? "all unpaid" : `${l.paid_hours}h paid, ${l.unpaid_hours}h unpaid`;

// Days that cost the same become one line, also across the free days between them.
export const dayRuns = (days: LeaveDay[]) => {
  const runs: { start: string; end: string; hours: number; paid_hours: number; unpaid_hours: number }[] = [];
  for (const d of days) {
    if (d.hours === 0) continue;
    const last = runs[runs.length - 1];
    if (last && last.hours === d.hours && last.paid_hours === d.paid_hours) last.end = d.day;
    else runs.push({ start: d.day, end: d.day, hours: d.hours, paid_hours: d.paid_hours, unpaid_hours: d.unpaid_hours });
  }
  return runs;
};

type Start = Pick<LeavePolicy, "id" | "effective_from">;

// Same rule as policy_hours_for_year in the backend. Policies are for one type, in order of start date.
export const policyForYear = <P extends Start>(policies: P[], year: number): P | undefined =>
  policies.filter((p) => p.effective_from <= `${year}-01-01`).pop() ??
  policies.find((p) => p.effective_from.startsWith(`${year}-`));

// Which balance years a policy decides, from firstYear on, in words.
export const countsFor = (policies: Start[], policy: Start, firstYear: number): string | null => {
  const lastYear = Math.max(firstYear, ...policies.map((p) => Number(p.effective_from.slice(0, 4)))) + 1;
  const years: number[] = [];
  for (let y = firstYear; y <= lastYear; y++) if (policyForYear(policies, y)?.id === policy.id) years.push(y);
  if (years.length === 0) return null;
  const last = years[years.length - 1];
  if (last === lastYear) return `${years[0]} onwards`;
  return years.length === 1 ? `${last}` : `${years[0]} to ${last}`;
};

const [jan, july, next] = ["2026-01-01", "2026-07-01", "2027-01-01"].map((d) => ({ id: d, effective_from: d }));
console.assert(
  countsFor([jan, july], jan, 2026) === "2026" &&
    countsFor([jan, july], july, 2026) === "2027 onwards" &&
    countsFor([july], july, 2026) === "2026 onwards" &&
    countsFor([jan, july, next], july, 2026) === null,
  "a policy that starts during a year counts from the next one, unless it is the first"
);
console.assert(
  inDays(84, 30) === "14 days" && inDays(-8, 40) === "-1 day" && inDays(14, 36) === "2 days",
  "inDays must use the person's own day"
);
const testDay = (day: string, hours: number, paid_hours: number) =>
  ({ day, hours, paid_hours, unpaid_hours: hours - paid_hours, start_time: null, end_time: null });
console.assert(
  dayRuns([
    testDay("2027-03-05", 8, 8), testDay("2027-03-06", 0, 0), testDay("2027-03-07", 0, 0),
    testDay("2027-03-08", 8, 8), testDay("2027-03-09", 8, 2), testDay("2027-03-10", 0, 0),
  ]).map((r) => `${r.start} ${r.end} ${r.unpaid_hours}`).join() === "2027-03-05 2027-03-08 0,2027-03-09 2027-03-09 6",
  "dayRuns must join equal days over a weekend and split where unpaid hours start"
);
