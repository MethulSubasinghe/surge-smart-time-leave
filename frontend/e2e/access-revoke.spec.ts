import { expect, test, type Page } from "@playwright/test";
import { openTab, signIn } from "./helpers";

const RESOURCE = "surge-global-pppm/rover-firmware";

// Rover is the only Robotics project.
async function openRoverTeam(page: Page) {
  await openTab(page, "Projects");
  await page.getByRole("button", { name: "Members & Resources" }).click();
  return page.getByRole("dialog", { name: "Members & Resources" });
}

// Devon, because no other spec uses him.
test("us31 removing a member asks IT to revoke the access, and IT approves it", async ({ browser }) => {
  const malik = await (await browser.newContext()).newPage();
  await signIn(malik, "malik.fernando@surge.global");
  let team = await openRoverTeam(malik);
  await team.getByRole("combobox", { name: "Member" }).selectOption({ label: "Devon Silva" });
  await team.getByRole("checkbox", { name: new RegExp(RESOURCE, "i") }).check();
  await team.getByRole("button", { name: "Request access (1)" }).click();
  await expect(team.getByRole("listitem").filter({ hasText: /Grant Devon Silva.*pending/ })).toBeVisible();

  const marcus = await (await browser.newContext()).newPage();
  await signIn(marcus, "it.manager@surge.global");
  await openTab(marcus, "Access requests");
  const row = marcus.getByRole("row", { name: /Devon Silva/ });
  await expect(row.getByRole("button")).toHaveText(["Approve", "Reject"]);
  await row.getByRole("button", { name: "Approve" }).click();
  await marcus.getByRole("dialog", { name: "Grant access" }).getByRole("button", { name: "Approve" }).click();
  await expect(marcus.getByText(/^Approved access to .* for Devon Silva/)).toBeVisible();
  await expect(row).toHaveCount(0);

  const manager = await (await browser.newContext()).newPage();
  await signIn(manager, "robotics.manager@surge.global");
  const managerTeam = await openRoverTeam(manager);
  const member = managerTeam.getByRole("listitem").filter({ hasText: "Devon Silva" });
  await member.getByRole("button", { name: "Remove" }).click();
  await expect(member.getByRole("button", { name: "Remove" })).toHaveCount(0);

  await malik.reload();
  team = await openRoverTeam(malik);
  const revoke = team.getByRole("listitem").filter({ hasText: /Revoke Devon Silva/ });
  await expect(revoke).toContainText("pending");
  await expect(revoke).toContainText("The person was removed from the project.");
  await expect(team).not.toContainText("Remove this access yourself"); // for IT only

  await marcus.reload();
  await openTab(marcus, "Access requests");
  await expect(row).toContainText("Revoke");
  await expect(row).toContainText("System");
  await expect(row).toContainText("The person was removed from the project.");
  await expect(row).toContainText("Remove this access yourself");
  await expect(row.getByRole("button")).toHaveText(["Approve"]);

  // The list on screen is old: the dialog must show the current step, or not open at all.
  const queue = "**/api/access-requests?status=pending";
  let gone = false;
  await marcus.route(queue, async (route) => {
    const response = await route.fetch();
    const rows = await response.json();
    await route.fulfill({ response, json: gone ? [] : rows.map((r: object) => ({ ...r, manual_step: "Do not remove this access." })) });
  });
  const dialog = marcus.getByRole("dialog", { name: "Revoke access" });
  await row.getByRole("button", { name: "Approve" }).click();
  await expect(dialog).toContainText("Do not remove this access.");
  await dialog.getByRole("button", { name: "Cancel" }).click();
  gone = true;
  await row.getByRole("button", { name: "Approve" }).click();
  await expect(marcus.getByRole("alert")).toContainText("is no longer waiting");
  await expect(dialog).toHaveCount(0);
  await marcus.unroute(queue);
  await marcus.reload();
  await openTab(marcus, "Access requests");

  await row.getByRole("button", { name: "Approve" }).click();
  await expect(dialog).toContainText("The person was removed from the project.");
  await expect(dialog).toContainText("Remove this access yourself");
  await expect(dialog.getByRole("textbox")).toHaveCount(1); // the note, no tool account
  await dialog.getByRole("button", { name: "Record revoke" }).click();
  await expect(marcus.getByText(/^Recorded the revoke of .* for Devon Silva\./)).toBeVisible();
  await expect(row).toHaveCount(0);
});
