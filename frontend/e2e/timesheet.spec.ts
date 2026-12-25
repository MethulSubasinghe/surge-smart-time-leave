import { expect, test, type Page } from "@playwright/test";

async function signIn(page: Page, email: string) {
  await page.goto("/");
  await page.locator('input[type="email"]').fill(email);
  await page.locator('input[type="password"]').fill(process.env.E2E_PASSWORD!);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
}

// Tabs past the fifth sit under More.
async function openTab(page: Page, name: string) {
  const tab = page.getByRole("button", { name, exact: true });
  const more = page.getByRole("button", { name: "More", exact: true });
  await expect(tab.or(more).first()).toBeVisible();
  if (!(await tab.isVisible())) await more.click();
  await tab.click();
}

async function openLastWeek(page: Page) {
  await openTab(page, "My timesheet");
  await page.getByRole("button", { name: "Go to last week" }).click();
  await expect(page.getByText("Last week", { exact: true })).toBeVisible();
}

test("us08 an employee submits last week's timesheet and it becomes read-only", async ({ page }) => {
  await signIn(page, "daniel.okafor@surge.global");
  await openLastWeek(page);

  await page.getByRole("checkbox", { name: /Acknowledge short days/ }).check();
  await page.getByRole("button", { name: "Submit timesheet" }).click();

  await expect(page.getByText("Timesheet submitted for approval.")).toBeVisible();
  await expect(page.getByText("This timesheet is read-only")).toBeVisible();
  await expect(page.getByRole("button", { name: "Submit timesheet" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Add a line" })).toHaveCount(0);
});

test("us33 a difference from the plan needs a reason, which survives a line edit", async ({ browser }) => {
  const alex = await (await browser.newContext()).newPage();
  await signIn(alex, "alex.rivera@surge.global");
  await openTab(alex, "Planning");
  await alex.getByLabel("Project", { exact: true }).selectOption({ label: "Nova (TECH-NOVA)" });
  await alex.getByRole("button", { name: "Previous week" }).click();
  await alex.getByLabel("Planned hours for Maya Fernando").fill("12");
  await alex.getByRole("button", { name: "Save planned hours" }).click();
  await expect(alex.getByText("Planned hours saved")).toBeVisible();

  const maya = await (await browser.newContext()).newPage();
  await signIn(maya, "maya.fernando@surge.global");
  await openLastWeek(maya);
  await maya.getByRole("button", { name: "Add a line" }).click();
  await maya.locator("#line-project").selectOption({ label: "Nova" });
  await maya.locator("#line-type").fill("development");
  const monday = await maya.locator("#line-day option").filter({ hasText: "Mon" }).getAttribute("value");
  await maya.locator("#line-day").selectOption(monday);
  await maya.locator("#line-hours").fill("6");
  await maya.getByRole("button", { name: "Add line", exact: true }).click();
  await expect(maya.getByText("Line added.")).toBeVisible();

  await maya.getByRole("checkbox", { name: /Acknowledge short days/ }).check();
  await maya.getByRole("button", { name: "Submit timesheet" }).click();
  await maya.getByLabel(/^Reason for Nova/).fill("The client moved the review.");
  // Editing a line hides the question; the typed reason must still be sent.
  await maya.getByRole("button", { name: "Edit hours" }).click();
  await maya.getByLabel(/^Hours for development/).fill("5");
  await maya.getByRole("button", { name: "Save", exact: true }).click();
  await expect(maya.getByLabel(/^Reason for Nova/)).toHaveCount(0);
  await maya.getByRole("button", { name: "Submit timesheet" }).click();
  await expect(maya.getByText("Timesheet submitted for approval.")).toBeVisible();

  await openTab(alex, "Approvals");
  await alex.getByRole("row", { name: /Maya Fernando/ }).getByText("Show hours").click();
  await expect(alex.getByText("The client moved the review.")).toBeVisible();
});
