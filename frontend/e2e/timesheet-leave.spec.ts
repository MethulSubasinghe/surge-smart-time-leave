import { expect, test } from "@playwright/test";
import { openTab, signIn } from "./helpers";

// A working day of last week (Saturday to Friday). Sick leave may start up to 14 days back, so it is always allowed.
const DAY_MS = 86_400_000;
const SEEDED_HOLIDAYS = ["02-04", "05-01", "12-25"];
const iso = (ms: number) => new Date(ms).toISOString().slice(0, 10);
const today = Date.parse(new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Colombo" }));
const lastSaturday = today - (((new Date(today).getUTCDay() + 1) % 7) + 7) * DAY_MS;
const day = [2, 3, 4, 5, 6].map((n) => iso(lastSaturday + n * DAY_MS)).find((d) => !SEEDED_HOLIDAYS.includes(d.slice(5)))!;
const dayLabel = new Date(day).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", timeZone: "UTC" });

// Rohan, because timesheet.spec.ts submits Daniel's last week in the same database.
test("us07 approved leave shows in last week's timesheet, which can be submitted", async ({ browser }) => {
  const rohan = await (await browser.newContext()).newPage();
  await signIn(rohan, "rohan.dias@surge.global");
  await openTab(rohan, "Leave");
  await rohan.getByLabel("Type of leave").selectOption({ label: "Sick leave" });
  await rohan.getByLabel("First day").fill(day);
  await rohan.getByRole("button", { name: "Send request" }).click();
  await expect(rohan.getByText(/was sent to Kavya Silva/)).toBeVisible();

  // The page stays open with 8 confirmed hours and 2h of overtime on that day while the leave is approved.
  await openTab(rohan, "My timesheet");
  await rohan.getByRole("button", { name: "Go to last week" }).click();
  await expect(rohan.getByText("Last week", { exact: true })).toBeVisible();
  await rohan.getByRole("button", { name: "Add a line" }).click();
  await rohan.locator("#line-type").fill("training");
  await rohan.locator("#line-day").selectOption(day);
  await rohan.locator("#line-hours").fill("8");
  await rohan.getByRole("button", { name: "Add line", exact: true }).click();
  await expect(rohan.getByText("Line added.")).toBeVisible();
  await rohan.getByRole("button", { name: "Add a line" }).click();
  await rohan.locator("#line-type").fill("campaign launch");
  await rohan.getByRole("checkbox", { name: "Overtime" }).check();
  await rohan.locator("#line-day").selectOption(day);
  await rohan.locator("#line-hours").fill("2");
  await rohan.getByLabel("Reason for overtime *").fill("Launch evening");
  await rohan.getByRole("button", { name: "Add line", exact: true }).click();
  const overtime = rohan.getByRole("row", { name: /^campaign launch/ });
  await expect(overtime).toBeVisible();
  const acknowledge = rohan.getByRole("checkbox", { name: /Acknowledge short days/ });
  await acknowledge.check();

  const kavya = await (await browser.newContext()).newPage();
  await signIn(kavya, "marketing.manager@surge.global");
  await openTab(kavya, "Approvals");
  await kavya.getByRole("listitem", { name: /^Rohan Dias/ }).getByRole("button", { name: "Approve", exact: true }).click();
  await expect(kavya.getByText(/^Approved Rohan Dias's leave/)).toBeVisible();

  await rohan.getByRole("button", { name: "Submit timesheet" }).click();
  await expect(rohan.getByRole("alert")).toContainText("Fix the flagged days before submitting");
  const column = rohan.getByRole("columnheader");
  await expect(column.filter({ hasText: dayLabel })).toBeVisible();
  const index = (await column.allInnerTexts()).findIndex((t) => t.startsWith(dayLabel));
  // The row's own header is not a cell, so the first day is cell 0.
  const leave = rohan.getByRole("row", { name: /^Leave/ }).getByRole("cell");
  const total = rohan.getByRole("row", { name: /^Day total/ }).getByRole("cell").nth(index - 1);
  await expect(leave.nth(index - 1)).toHaveText("8h off");
  await expect(total).toHaveText("8 / 0");
  await expect(column.nth(index)).toContainText("Over the day's hours");
  await expect(column.nth(index)).toContainText("Overtime on a full day of leave");
  await expect(acknowledge).not.toBeChecked();
  await rohan.getByRole("row", { name: /^training/ }).getByRole("button", { name: "Remove", exact: true }).click();
  await expect(total).toHaveText("0 / 0");
  await overtime.getByRole("button", { name: "Remove", exact: true }).click();
  await expect(overtime.getByRole("button", { name: "Restore" })).toBeVisible();

  await acknowledge.check();
  await rohan.getByRole("button", { name: "Submit timesheet" }).click();
  await expect(rohan.getByText("Timesheet submitted for approval.")).toBeVisible();
  await expect(leave.nth(index - 1)).toHaveText("8h off");
});
