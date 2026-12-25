import type { LeavePolicy } from "./types";

export const FULL_TIME_WEEK = 40; // allowances and per-request limits are stated for this week

// What one leave day costs this person: a fifth of their week, down to 0.25h, as day_limit does in the backend.
export const dayHours = (weeklyHours: number) => Math.floor((weeklyHours * 4) / 5) / 4;

export const inDays = (hours: number, weeklyHours: number) => {
  const days = Number((hours / (dayHours(weeklyHours) || weeklyHours / 5)).toFixed(2));
  return `${days} ${Math.abs(days) === 1 ? "day" : "days"}`;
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
