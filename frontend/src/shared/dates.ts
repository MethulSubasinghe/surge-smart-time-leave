export const TZ = "Asia/Colombo";
export const DAY_MS = 86_400_000;

// ISO dates parse as UTC midnight, so plain UTC day arithmetic never shifts a date.
export const addDays = (iso: string, n: number) =>
  new Date(Date.parse(iso) + n * DAY_MS).toISOString().slice(0, 10);
export const todayInColombo = () => new Date().toLocaleDateString("en-CA", { timeZone: TZ });
export const saturdayOf = (iso: string) => addDays(iso, -((new Date(iso).getUTCDay() + 1) % 7));
export const weekDays = (weekStart: string) => Array.from({ length: 7 }, (_, n) => addDays(weekStart, n));
console.assert(
  saturdayOf("2026-12-18") === "2026-12-12" &&
    saturdayOf("2026-12-19") === "2026-12-19" &&
    saturdayOf("2027-01-01") === "2026-12-26",
  "saturdayOf must return the Saturday on or before the date"
);
console.assert(weekDays("2026-12-12")[6] === "2026-12-18", "weekDays must span the 7 days from week_start");

export const dayLabel = (iso: string) =>
  new Date(iso).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", timeZone: "UTC" });
export const dateLabel = (iso: string) =>
  new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
// "Sat 19 Dec – Fri 25 Dec 2026"; the first year only where it differs.
export const weekLabel = (weekStart: string) => {
  const friday = addDays(weekStart, 6);
  const label = (iso: string) => `${dayLabel(iso)} ${dateLabel(iso).replace(/^\d+ /, "")}`;
  const first = label(weekStart);
  return `${weekStart.slice(0, 4) === friday.slice(0, 4) ? first.replace(/ \d{4}$/, "") : first} – ${label(friday)}`;
};
console.assert(
  weekLabel("2026-12-26") === "Sat 26 Dec 2026 – Fri 1 Jan 2027" && weekLabel("2026-11-28") === "Sat 28 Nov – Fri 4 Dec 2026",
  "weekLabel must name the month of both days, and both years where they differ"
);
export const thisAndNextYear = () => {
  const year = Number(todayInColombo().slice(0, 4));
  return [year, year + 1];
};
export const fullDateLabel = (iso: string) =>
  new Date(iso).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
export const dateRange = (start: string, end: string) =>
  start === end ? fullDateLabel(start) : `${fullDateLabel(start)} to ${fullDateLabel(end)}`;
// Server messages carry ISO dates.
export const withReadableDates = (text: string) => text.replace(/\b\d{4}-\d{2}-\d{2}\b/g, dateLabel);
