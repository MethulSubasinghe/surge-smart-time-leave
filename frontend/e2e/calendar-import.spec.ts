import { expect, test } from "@playwright/test";
import { openTab, signIn } from "./helpers";

// Nina, because no other spec changes her data: google-calendar.spec.ts only signs in as her. The date does not matter: only the counts are checked.
const NINA = "nina.kaur@surge.global";
const good = [
  "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//e2e//EN", "BEGIN:VEVENT", "UID:e2e-import-1",
  "DTSTAMP:20261201T000000Z", "DTSTART:20261208T040000Z", "DTEND:20261208T050000Z", "SUMMARY:Lumen review",
  `ATTENDEE;PARTSTAT=ACCEPTED:mailto:${NINA}`, "END:VEVENT", "END:VCALENDAR", "",
].join("\r\n");

test("us19 a failed calendar import says what to do, and the next one works without duplicates", async ({ page }) => {
  await signIn(page, NINA);
  await openTab(page, "My timesheet");
  const file = page.getByLabel("Import calendar (.ics)");
  const upload = (text: string) =>
    file.setInputFiles({ name: "calendar.ics", mimeType: "text/calendar", buffer: Buffer.from(text) });

  await upload("this is not a calendar");
  const problem = page.getByRole("alert");
  await expect(problem).toContainText("The file is not a calendar (.ics) file. Nothing was changed.");
  await expect(problem).toContainText("Importing again adds no meeting twice.");

  const source = page.getByRole("region", { name: "Where your suggestions come from" });
  await openTab(page, "Account & Security");
  await expect(source).toContainText("The last file import failed");
  await expect(source).toContainText("Choose the .ics file that your calendar program exported.");

  await openTab(page, "My timesheet");
  await upload(good);
  await expect(page.getByText("Calendar imported: 1 new, 0 updated, 0 unchanged, 0 skipped.")).toBeVisible();
  await expect(problem).toHaveCount(0);
  await upload(good);
  await expect(page.getByText("Calendar imported: 0 new, 0 updated, 1 unchanged, 0 skipped.")).toBeVisible();

  await openTab(page, "Account & Security");
  await expect(source).toContainText("Last file import:");
  await expect(source).not.toContainText("The last file import failed");
});
