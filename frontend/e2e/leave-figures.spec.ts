import { expect, test, type Page } from "@playwright/test";
import { futureDay, nextYear, openTab, signIn } from "./helpers";

// Nothing is sent here, so no other spec's balance changes. Nina has no leave in any spec.
async function openLeaveForm(page: Page) {
  await signIn(page, "nina.kaur@surge.global");
  await openTab(page, "Leave");
  await page.getByLabel("Type of leave").selectOption({ label: "Annual leave" });
  return page.locator("form").filter({ has: page.getByRole("heading", { name: "What this leave costs" }) });
}

test("us05 the hours of typed times are previewed before sending", async ({ page }) => {
  const form = await openLeaveForm(page);
  await page.getByLabel("First day").fill(futureDay);
  await page.getByLabel("Part of the day").selectOption("custom");
  await page.getByLabel("From", { exact: true }).fill("10:00");
  await page.getByLabel("To", { exact: true }).fill("12:00");
  await expect(form.getByText(/^2h \(.*\), all paid$/)).toBeVisible();
  await expect(form.getByText(new RegExp(`^Balance for ${nextYear}: 112h .* before, 110h .* after$`))).toBeVisible();
});

test("us04 us05 a shortfall over two years is explained for each year", async ({ page }) => {
  const form = await openLeaveForm(page);
  await page.getByLabel("First day").fill(`${nextYear}-12-01`);
  await page.getByLabel("Last day").fill(`${nextYear + 1}-01-15`);
  await expect(form.getByText(new RegExp(`^Balance for ${nextYear}: 112h .* before, 0h .* after$`))).toBeVisible();
  await expect(form.getByText(new RegExp(`^Balance for ${nextYear + 1}: 112h`))).toBeVisible();
  await expect(form.getByRole("list", { name: "Warnings" })).toContainText(/above the balance and will be unpaid/);
});

test("us25 the utilisation formula is on the screen", async ({ page }) => {
  await signIn(page, "elena.vance@surge.global");
  await openTab(page, "Reports");
  await expect(page.getByText(/÷ available hours/)).toBeVisible();
  await expect(page.getByText(/Overtime counts as approved work/)).toBeVisible();
});
