import { expect, test, type Page } from "@playwright/test";
import { openTab, signIn } from "./helpers";

// The browser answers for Google and for the app's own Google endpoints: nothing leaves this machine.
async function fakeCalendar(page: Page, live: Record<string, unknown>) {
  await page.route("**/api/integrations/sources/me", async (route) => {
    const response = await route.fetch();
    const sources = await response.json();
    Object.assign(sources.find((s: { source: string }) => s.source === "calendar").live_calendar, live);
    await route.fulfill({ response, json: sources });
  });
}

test("us34 a person connects Google Calendar, a sync fails and works again, and they disconnect", async ({ page }) => {
  const live: Record<string, unknown> = { available: true, connected: false };
  await fakeCalendar(page, live);
  let answer = "connect_error=scope";
  let refuse = true;
  await page.route("**/api/integrations/google/connect", (route) => {
    if (refuse) return route.fulfill({ status: 409, json: { detail: "Not possible now." } });
    live.connected = answer === "connected=google";
    return route.fulfill({ json: { authorize_url: `/?${answer}` } });
  });
  await signIn(page, "nina.kaur@surge.global");
  await openTab(page, "Account & Security");
  const google = page.getByRole("group", { name: /Google Calendar/ });
  await expect(google).toContainText("Other entries are looked at but not stored. It never reads the guest list.");

  await google.getByRole("button", { name: "Connect Google Calendar" }).click();
  await expect(google.getByRole("alert")).toHaveText("Not possible now."); // next to the button, not at the top
  refuse = false;
  await google.getByRole("button", { name: "Connect Google Calendar" }).click();
  await expect(page.getByText(/not connected, because reading your calendar was not allowed/)).toBeVisible();
  answer = "connected=google";
  await google.getByRole("button", { name: "Connect Google Calendar" }).click();
  await expect(page.getByText(/^Google Calendar connected\./)).toBeVisible();

  await page.route("**/api/integrations/google/sync", (route) => {
    Object.assign(live, { last_error_code: "google_unavailable", recovery_action: "try_again_later" });
    return route.fulfill({ status: 503, json: { detail: "Google Calendar did not answer in time. Try again later." } });
  });
  await google.getByRole("button", { name: "Sync now" }).click();
  await expect(google.getByRole("alert")).toHaveText(
    "The sync failed. Google Calendar did not answer in time. Try again later."
  );

  // A failed disconnect is told too, next to the saved failure of the sync.
  await page.route("**/api/integrations/google/connection", (route) => route.fulfill({ status: 503, json: { detail: "Not now." } }));
  await google.getByRole("button", { name: "Disconnect" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Disconnect" }).click();
  await expect(google.getByRole("alert")).toHaveText([/^The last sync failed.*Nothing was changed\. Try again later\.$/, "Not disconnected. Not now."]);

  await page.route("**/api/integrations/google/sync", (route) => {
    Object.assign(live, { last_error_code: null, recovery_action: null, last_sync_at: new Date().toISOString() });
    return route.fulfill({
      json: {
        imported: 2, updated: 1, unchanged: 0, skipped_cancelled: 0, skipped_all_day: 0, skipped_declined: 0,
        skipped_not_invited: 3, skipped_no_end: 0, skipped_invalid: 0, skipped_outside_period: 0,
      },
    });
  });
  await google.getByRole("button", { name: "Sync now" }).click();
  await expect(google.getByRole("status")).toHaveText(
    "Google Calendar synced: 2 new, 1 updated or withdrawn, 0 unchanged, 3 skipped (3 without other guests)."
  );
  await expect(google.getByRole("alert")).toHaveCount(0);

  await page.route("**/api/integrations/google/connection", (route) => {
    live.connected = false;
    return route.fulfill({ json: [] });
  });
  await google.getByRole("button", { name: "Disconnect" }).click();
  const dialog = page.getByRole("dialog", { name: "Disconnect Google Calendar?" });
  await expect(dialog).toContainText("The activity already collected and your timesheet lines stay.");
  await dialog.getByRole("button", { name: "Disconnect" }).click();
  await expect(google.getByRole("status")).toContainText("Google Calendar disconnected.");
  await expect(google.getByRole("button")).toHaveText(["Connect Google Calendar"]);
});

test("us34 without a set-up there is no Google button, and the file import stays", async ({ page }) => {
  await fakeCalendar(page, { available: false, connected: false });
  await signIn(page, "nina.kaur@surge.global");
  await openTab(page, "Account & Security");
  const google = page.getByRole("group", { name: /Google Calendar/ });
  await expect(google).toContainText("not set up in this app yet");
  await expect(google.getByRole("button")).toHaveCount(0);
  await openTab(page, "My timesheet");
  await expect(page.getByLabel("Import calendar (.ics)")).toBeEnabled();
});

test("us34 the timesheet asks for one week at a time and ends on the week chosen last", async ({ page }) => {
  await signIn(page, "nina.kaur@surge.global");
  let open = 0;
  let most = 0;
  const weeks: string[] = [];
  await page.route("**/api/timesheets/me?*", async (route) => {
    most = Math.max(most, ++open);
    weeks.push(new URL(route.request().url()).searchParams.get("week_start")!);
    await new Promise((done) => setTimeout(done, 1000));
    open--;
    // The first one is slow and then fails: the next must still be asked for.
    await (weeks.length === 1 ? route.fulfill({ status: 503, json: { detail: "Too slow." } }) : route.continue());
  });
  await openTab(page, "My timesheet");
  for (let i = 0; i < 3; i++) await page.getByRole("button", { name: "Previous week" }).click();
  await expect(page.getByRole("button", { name: "Add a line" })).toBeEnabled();
  await expect(page.getByRole("alert")).toHaveCount(0);
  expect(most).toBe(1);
  expect(weeks).toHaveLength(2); // the weeks passed on the way are never asked for
  expect(Date.parse(weeks[0]) - Date.parse(weeks[1])).toBe(21 * 86_400_000);
});

test("us24 a person switches approved leave in Google Calendar on and off again", async ({ page }) => {
  const leave: Record<string, unknown> = {
    enabled: false, last_sync_at: null, last_attempt_at: null, last_error_code: null, recovery_action: null, requests: [],
  };
  await fakeCalendar(page, { available: true, connected: true, leave });
  const asked: string[] = [];
  let answer = "connect_error=scope";
  await page.route("**/api/integrations/google/connect**", (route) => {
    asked.push(new URL(route.request().url()).search);
    if (answer === "connected=google") Object.assign(leave, { enabled: true, requests: [{ leave_request_id: "a", status: "pending" }] });
    return route.fulfill({ json: { authorize_url: `/?${answer}` } });
  });
  await signIn(page, "nina.kaur@surge.global");
  await openTab(page, "Account & Security");
  const google = page.getByRole("group", { name: /Google Calendar/ });
  const show = google.getByRole("switch", { name: "Show my approved leave in Google Calendar" });
  await expect(show).not.toBeChecked();
  await expect(google).toContainText('Entries are called "Out of office", are private and show as busy.');
  await expect(google).toContainText("not at the moment of approval");

  await show.click();
  await expect(page.getByText(/access to events was not allowed\. Nothing was changed/)).toBeVisible();
  await expect(show).not.toBeChecked();
  answer = "connected=google";
  await show.click();
  await expect(page.getByText(/^Your approved leave will be shown in Google Calendar\./)).toBeVisible();
  expect(asked).toEqual(["?leave_events=true", "?leave_events=true"]);
  await expect(show).toBeChecked();
  await expect(google).toContainText("1 leave request: 1 waiting for the next sync.");

  await page.route("**/api/integrations/google/sync", (route) => {
    Object.assign(leave, {
      last_sync_at: new Date().toISOString(), requests: [{ leave_request_id: "a", status: "written" }],
    });
    return route.fulfill({
      json: {
        imported: 0, updated: 0, unchanged: 0, skipped_cancelled: 0, skipped_all_day: 0, skipped_declined: 0,
        skipped_not_invited: 0, skipped_no_end: 0, skipped_invalid: 0, skipped_outside_period: 0,
      },
    });
  });
  await google.getByRole("button", { name: "Sync now" }).click();
  await expect(google).toContainText("1 leave request: 1 shown in Google Calendar.");
  await google.getByRole("button", { name: "Disconnect" }).click();
  await expect(page.getByRole("dialog")).toContainText("Leave entries already written stay in your Google Calendar.");
  await page.getByRole("dialog").getByRole("button", { name: "Keep connected" }).click();

  // Google is down: the switch is off at once, the entries wait for the next sync.
  await page.route("**/api/integrations/google/leave-events", (route) => {
    Object.assign(leave, {
      enabled: false, last_error_code: "google_unavailable", recovery_action: "try_again_later",
      requests: [{ leave_request_id: "a", status: "failed" }],
    });
    return route.fulfill({ json: [{ source: "calendar", live_calendar: { leave } }] });
  });
  await show.click();
  await expect(show).not.toBeChecked();
  await expect(google).toContainText("the entries of 1 leave request still wait to be removed");
  await expect(google.getByRole("alert")).toContainText("Google Calendar did not answer in time. Try again later.");
});
