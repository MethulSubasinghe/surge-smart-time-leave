import { expect, type Page } from "@playwright/test";

export async function signIn(page: Page, email: string) {
  await page.goto("/");
  await page.locator('input[type="email"]').fill(email);
  await page.locator('input[type="password"]').fill(process.env.E2E_PASSWORD!);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
}

// Tabs past the fifth sit under More.
export async function openTab(page: Page, name: string) {
  const tab = page.getByRole("button", { name, exact: true });
  const more = page.getByRole("button", { name: /^More(,|$)/ }); // its name is longer when it holds the current page
  await expect(tab.or(more).first()).toBeVisible();
  if (!(await tab.isVisible())) await more.click();
  await tab.click();
}

// The second Wednesday of March next year: always in the future, a working day and no seeded holiday.
export const nextYear = new Date().getUTCFullYear() + 1;
const march = new Date(Date.UTC(nextYear, 2, 8));
march.setUTCDate(8 + ((3 - march.getUTCDay() + 7) % 7));
export const futureDay = march.toISOString().slice(0, 10);

/** Available hours of annual leave next year, on the Leave tab. */
export async function annualHoursNextYear(page: Page) {
  await page.getByRole("button", { name: String(nextYear), exact: true }).click();
  await expect(page.getByRole("heading", { name: `Balances for ${nextYear}` })).toBeVisible();
  const card = page.getByRole("heading", { name: "Annual leave", exact: true, level: 3 }).first().locator("..");
  return Number.parseFloat(await card.locator("dd").last().innerText());
}
