import { expect, test } from "@playwright/test";
import { annualHoursNextYear, futureDay as day, openTab, signIn } from "./helpers";

test("us05 us06 us11 an employee asks for leave, the manager approves it, and the balance goes down", async ({ browser }) => {
  const daniel = await (await browser.newContext()).newPage();
  await signIn(daniel, "daniel.okafor@surge.global");
  await openTab(daniel, "Leave");
  const before = await annualHoursNextYear(daniel);

  const send = daniel.getByRole("button", { name: "Send request" });
  await expect(send).toBeDisabled();
  await daniel.getByLabel("Type of leave").selectOption({ label: "Annual leave" });
  await daniel.getByLabel("First day").fill(day);
  await daniel.getByLabel("Reason (optional)").fill("My sister's wedding");
  await expect(daniel.getByText("Sarah Chen will decide this request.")).toBeVisible();
  await send.click();
  await expect(daniel.getByText(/^Your request for .* was sent to Sarah Chen: 8h, all paid\.$/)).toBeVisible();
  await expect(daniel.getByLabel("First day")).toHaveValue("");

  const mine = daniel.getByRole("region", { name: "My requests" }).getByRole("listitem");
  await expect(mine).toHaveCount(1);
  await expect(mine.getByText("Waiting for a decision")).toBeVisible();

  const sarah = await (await browser.newContext()).newPage();
  await signIn(sarah, "tech.manager@surge.global");
  await openTab(sarah, "Approvals");
  await expect(sarah.getByRole("heading", { name: "Leave requests (1)" })).toBeVisible();
  await expect(sarah.getByText("My sister's wedding")).toBeVisible();
  await sarah.getByRole("button", { name: "Approve", exact: true }).first().click();
  await expect(sarah.getByText(/^Approved Daniel Okafor's leave/)).toBeVisible();
  await expect(sarah.getByText("No leave requests waiting for you.")).toBeVisible();

  await daniel.reload();
  await openTab(daniel, "Leave");
  await expect(mine.getByText("Approved", { exact: true })).toBeVisible();
  await expect(mine.getByRole("button", { name: /^Withdraw/ })).toHaveCount(0);
  expect(await annualHoursNextYear(daniel)).toBe(before - 8);
});

test("us05 when the answer is lost, the saved request shows up and cannot be sent twice", async ({ page }) => {
  await signIn(page, "priya.nair@surge.global");
  await openTab(page, "Leave");
  await page.route("**/api/leave/requests", async (route) => {
    await route.fetch(); // the server saves it
    await route.abort();
  });
  await page.getByLabel("Type of leave").selectOption({ label: "Annual leave" });
  await page.getByLabel("First day").fill(day);
  await page.getByLabel("Reason (optional)").fill("Moving house");
  const send = page.getByRole("button", { name: "Send request" });
  await send.click();

  await expect(page.getByText(/could not confirm that your request arrived/)).toBeVisible();
  await expect(page.getByRole("region", { name: "My requests" }).getByRole("listitem")).toHaveCount(1);
  await expect(page.getByText(/^This overlaps other leave/)).toBeVisible();
  await expect(send).toBeDisabled();
  await expect(page.getByLabel("First day")).toHaveValue(day);
  await expect(page.getByLabel("Reason (optional)")).toHaveValue("Moving house");
});
