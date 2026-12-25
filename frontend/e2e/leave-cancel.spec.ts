import { expect, test } from "@playwright/test";
import { annualHoursNextYear, futureDay, openTab, signIn } from "./helpers";

// Kevin and Tara, because the other specs use neither them nor Kevin's manager.
test("us12 approved leave is cancelled when the manager agrees, and the balance returns", async ({ browser }) => {
  const kevin = await (await browser.newContext()).newPage();
  await signIn(kevin, "kevin.rodrigo@surge.global");
  await openTab(kevin, "Leave");
  const before = await annualHoursNextYear(kevin);
  await kevin.getByLabel("Type of leave").selectOption({ label: "Annual leave" });
  await kevin.getByLabel("First day").fill(futureDay);
  await kevin.getByRole("button", { name: "Send request" }).click();
  await expect(kevin.getByText(/was sent to Marcus Patel/)).toBeVisible();

  const marcus = await (await browser.newContext()).newPage();
  await signIn(marcus, "it.manager@surge.global");
  await openTab(marcus, "Approvals");
  const waiting = marcus.getByRole("listitem", { name: /^Kevin Rodrigo/ });
  await waiting.getByRole("button", { name: "Approve", exact: true }).click();
  await expect(marcus.getByText(/^Approved Kevin Rodrigo's leave/)).toBeVisible();

  await kevin.reload();
  await openTab(kevin, "Leave");
  expect(await annualHoursNextYear(kevin)).toBe(before - 8);
  const mine = kevin.getByRole("region", { name: "My requests" }).getByRole("listitem");
  await mine.getByRole("button", { name: /^Ask to cancel/ }).click();
  const dialog = kevin.getByRole("dialog", { name: "Ask to cancel this leave" });
  await expect(dialog.getByText(/stays valid until your manager agrees/)).toBeVisible();
  await dialog.getByLabel("Reason (optional)").fill("The trip moved");
  await dialog.getByRole("button", { name: "Ask to cancel" }).click();
  await expect(mine.getByText("Cancellation requested")).toBeVisible();
  await expect(mine.getByText(/stays valid until Marcus Patel agrees/)).toBeVisible();
  expect(await annualHoursNextYear(kevin)).toBe(before - 8);

  await marcus.reload();
  await openTab(marcus, "Approvals");
  await expect(waiting.getByText(/The trip moved/)).toBeVisible();
  await expect(waiting.getByText("If you agree, 8h go back to the balance.")).toBeVisible();
  await expect(waiting.getByRole("button")).toHaveText(["Agree to cancel", "Refuse"]);
  await waiting.getByRole("button", { name: "Agree to cancel" }).click();
  await expect(marcus.getByText(/^Cancelled Kevin Rodrigo's leave/)).toBeVisible();
  await expect(waiting).toHaveCount(0);

  await kevin.reload();
  await openTab(kevin, "Leave");
  await expect(mine.getByText("Cancelled", { exact: true })).toBeVisible();
  await expect(mine.getByRole("button")).toHaveCount(0);
  expect(await annualHoursNextYear(kevin)).toBe(before);
});

test("us14 a described leave fills the form and sends nothing", async ({ page }) => {
  const sent: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().endsWith("/api/leave/requests")) sent.push(r.url());
  });
  await signIn(page, "tara.sen@surge.global");
  await openTab(page, "Leave");
  await page.getByLabel("Reason (optional)").fill("Private words");

  const previewed = page.waitForResponse((r) => r.url().endsWith("/api/leave/preview"));
  await page.getByLabel("Describe your leave in your own words").fill("sick tomorrow morning");
  const today = Date.parse(new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Colombo" }));
  const tomorrow = new Date(today + 86_400_000);
  await page.getByLabel("Describe your leave in your own words").press("Enter");

  const fullDate = tomorrow.toLocaleDateString("en-GB", {
    weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: "UTC",
  });
  await expect(page.getByText(`Understood: Sick leave, ${fullDate}, morning.`)).toBeVisible();
  await expect(page.getByLabel("Type of leave").locator("option:checked")).toHaveText("Sick leave");
  await expect(page.getByLabel("First day")).toHaveValue(tomorrow.toISOString().slice(0, 10));
  await expect(page.getByLabel("Last day")).toHaveValue(tomorrow.toISOString().slice(0, 10));
  await expect(page.getByLabel("Part of the day")).toHaveValue("morning");
  await expect(page.getByLabel("Reason (optional)")).toHaveValue("Private words");
  // The preview refuses a weekend or a holiday, so only that it ran is certain.
  await previewed;
  await page.reload();
  await openTab(page, "Leave");
  await expect(page.getByText("You have not asked for leave yet.")).toBeVisible();
  expect(sent).toEqual([]);
});
