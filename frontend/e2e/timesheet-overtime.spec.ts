import { expect, test, type Page } from "@playwright/test";
import { openTab, signIn } from "./helpers";

const REASON = "Warehouse test before the client visit";

async function seesOvertimeApart(page: Page) {
  await openTab(page, "Approvals");
  const summary = page.getByRole("row", { name: /^Priya Nair/ });
  await expect(summary).toContainText("Rover • 0h normal, 3h overtime");
  await summary.getByRole("button", { name: "Show hours" }).click();
  const line = page.getByRole("row", { name: /^firmware/ });
  await expect(line.getByText("Overtime", { exact: true })).toBeVisible();
  await expect(line.getByText(`Reason: ${REASON}`)).toBeVisible();
  // Saturday is the first day of the week.
  await expect(page.getByRole("row", { name: /^Normal hours/ }).getByRole("cell").first()).toHaveText("–");
  await expect(page.getByRole("row", { name: /^Overtime/ }).getByRole("cell").first()).toHaveText("3");
  return summary;
}

// Priya, because no other spec submits her week. This week's Saturday is never in the future.
test("us36 weekend overtime with a reason reaches both approvers apart from normal hours", async ({ browser }) => {
  const priya = await (await browser.newContext()).newPage();
  await signIn(priya, "priya.nair@surge.global");
  await openTab(priya, "My timesheet");
  await priya.getByRole("button", { name: "Add a line" }).click();
  await priya.locator("#line-project").selectOption({ label: "Rover" });
  await priya.locator("#line-type").fill("firmware");
  const saturday = priya.locator("#line-day option").filter({ hasText: "Sat" });
  await expect(saturday).toBeDisabled();
  await priya.getByRole("checkbox", { name: "Overtime" }).check();
  await priya.locator("#line-day").selectOption(await saturday.getAttribute("value"));
  await priya.locator("#line-hours").fill("3");
  const add = priya.getByRole("button", { name: "Add line", exact: true });
  await add.click(); // the browser stops it: no reason yet
  await expect(priya.getByLabel("Reason for overtime *")).toBeFocused();
  await priya.getByLabel("Reason for overtime *").fill(REASON);
  await add.click();
  await expect(priya.getByText("Line added.")).toBeVisible();
  await expect(priya.getByRole("row", { name: /^Day total/ }).getByRole("cell").first()).toHaveText("0 / 0");
  await expect(priya.getByRole("row", { name: /^Overtime/ }).getByRole("cell").first()).toHaveText("3");

  await priya.getByRole("checkbox", { name: /Acknowledge short days/ }).check();
  await priya.getByRole("button", { name: "Submit timesheet" }).click();
  await expect(priya.getByText("Timesheet submitted for approval.")).toBeVisible();

  const malik = await (await browser.newContext()).newPage();
  await signIn(malik, "malik.fernando@surge.global");
  const waiting = await seesOvertimeApart(malik);
  await waiting.getByRole("button", { name: "Approve", exact: true }).click();
  await expect(malik.getByText(/^Approved Priya Nair's timesheet/)).toBeVisible();

  const manager = await (await browser.newContext()).newPage();
  await signIn(manager, "robotics.manager@surge.global");
  await seesOvertimeApart(manager);
});
