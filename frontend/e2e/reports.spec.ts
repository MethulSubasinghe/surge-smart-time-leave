import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { openTab, signIn } from "./helpers";

// A working day of next week (Saturday to Friday): leave cannot start in the past.
const DAY_MS = 86_400_000;
const SEEDED_HOLIDAYS = ["02-04", "05-01", "12-25"];
const iso = (ms: number) => new Date(ms).toISOString().slice(0, 10);
const today = Date.parse(new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Colombo" }));
const nextSaturday = today + (7 - ((new Date(today).getUTCDay() + 1) % 7)) * DAY_MS;
const day = [2, 3, 4, 5, 6].map((n) => iso(nextSaturday + n * DAY_MS)).find((d) => !SEEDED_HOLIDAYS.includes(d.slice(5)))!;

// Liam and Claire, because no other spec uses the Design department.
test("us13 us22 approved leave lowers a manager's team capacity and is in the CSV that HR downloads", async ({ browser }) => {
  const liam = await (await browser.newContext()).newPage();
  await signIn(liam, "liam.perera@surge.global");
  await openTab(liam, "Leave");
  await liam.getByLabel("Type of leave").selectOption({ label: "Annual leave" });
  await liam.getByLabel("First day").fill(day);
  await liam.getByLabel("Reason (optional)").fill("Private words");
  await liam.getByRole("button", { name: "Send request" }).click();
  await expect(liam.getByText(/was sent to Claire Wijesinghe: 4h/)).toBeVisible();

  const claire = await (await browser.newContext()).newPage();
  await signIn(claire, "design.manager@surge.global");
  const cells = claire.getByRole("row", { name: /^Liam Perera/ }).getByRole("cell");
  const openNextWeek = async () => {
    await openTab(claire, "Planning");
    await claire.getByRole("button", { name: "Team capacity" }).click();
    await claire.getByRole("button", { name: "Go to next week" }).click();
    await expect(claire.getByText("Next week", { exact: true })).toBeVisible();
  };
  await openNextWeek();
  await expect(cells.nth(4)).toHaveText("4h waiting"); // scheduled, holiday, approved leave, available, pending
  await expect(cells.nth(2)).toHaveText("0h");
  const available = Number.parseFloat(await cells.nth(3).innerText());

  await openTab(claire, "Approvals");
  await claire.getByRole("listitem", { name: /^Liam Perera/ }).getByRole("button", { name: "Approve", exact: true }).click();
  await expect(claire.getByText(/^Approved Liam Perera's leave/)).toBeVisible();
  await openNextWeek();
  await expect(cells.nth(2)).toHaveText("4h");
  await expect(cells.nth(3)).toHaveText(`${available - 4}h`);
  await expect(cells.nth(4)).toHaveText("0h");
  await expect(claire.getByRole("main")).not.toContainText(/Annual leave|Private words/);

  // Amara is not HR's manager: any member of HR may export.
  const amara = await (await browser.newContext()).newPage();
  await signIn(amara, "amara.sen@surge.global");
  await openTab(amara, "Reports");
  await amara.getByLabel("From").fill(day);
  await amara.getByLabel("To (inclusive)").fill(day);
  await amara.getByLabel("Department").selectOption({ label: "Design" });
  await expect(amara.getByRole("button", { name: "Download CSV" })).toHaveCount(0); // no file for dates not shown
  await amara.getByRole("button", { name: "Show", exact: true }).click();
  await expect(amara.getByText("1 row", { exact: true })).toBeVisible();

  // An expired token is renewed on the way.
  await amara.evaluate(() => sessionStorage.setItem("surge_access_token", "expired"));
  const downloading = amara.waitForEvent("download");
  await amara.getByRole("button", { name: "Download CSV" }).click();
  const file = await downloading;
  expect(file.suggestedFilename()).toBe(`approved-time-and-leave_${day}_${day}.csv`);
  const text = readFileSync(await file.path(), "utf8");
  expect(text.startsWith("\uFEFF")).toBe(true); // Excel needs the mark to read names in any script
  const lines = text.slice(1).trimEnd().split("\r\n");
  expect(lines).toContain('"Time zone","Asia/Colombo (all dates and times)"');
  expect(lines.slice(-2)).toEqual([
    '"Employee","Email","Department","Date","Record","Category","Project","Hours","Paid leave hours","Unpaid leave hours","Paid exception hours","Status"',
    `"Liam Perera","liam.perera@surge.global","Design","${day}","Leave","Annual leave","","4.00","4.00","0.00","0.00","Approved"`,
  ]);
  expect(text).not.toContain("Private words");
});

test("us13 us22 us25 each role sees only its own reports", async ({ browser }) => {
  const elena = await (await browser.newContext()).newPage();
  await signIn(elena, "elena.vance@surge.global");
  await openTab(elena, "Planning");
  await expect(elena.getByRole("heading", { name: "Planning", level: 1 })).toBeVisible();
  await expect(elena.getByRole("button", { name: "Team capacity" })).toHaveCount(0);
  await openTab(elena, "Reports");
  await expect(elena.getByRole("region", { name: "Whole organisation" })).toContainText(/\d%/);
  await expect(elena.getByRole("button", { name: "Download CSV" })).toHaveCount(0);

  const amara = await (await browser.newContext()).newPage();
  await signIn(amara, "amara.sen@surge.global");
  await openTab(amara, "Reports");
  await expect(amara.getByRole("heading", { name: "Export approved time and leave" })).toBeVisible();
  await expect(amara.getByRole("heading", { name: "Utilisation" })).toHaveCount(0);
});
