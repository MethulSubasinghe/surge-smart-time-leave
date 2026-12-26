import { TZ } from "./dates";
import type { CalendarImportResult, RecoveryAction, SourceInfo, SyncErrorCode } from "./types";

export const whenLabel = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short", timeZone: TZ });

export const SYNC_ERRORS: Record<SyncErrorCode, string> = {
  file_too_large: "The file is larger than 1 MB.",
  not_a_calendar: "The file is not a calendar (.ics) file.",
  import_conflict: "Another import or sync of your calendar was running at the same time.",
  unexpected: "Something went wrong in this app.",
  google_access_ended: "Google has ended this app's access to your calendar.",
  google_permission: "Google did not give this app the access it needs to your calendar.",
  google_rate_limited: "Google is limiting requests for now.",
  google_unavailable: "Google Calendar did not answer in time.",
  google_setup: "Google refused this app's set-up.",
};

export const RECOVERY: Record<RecoveryAction, string> = {
  turn_on_collection: "Turn collection on in Account & Security, under Privacy Controls.",
  connect_account: "Connect your account under Tool accounts.",
  ask_it_to_link: "Ask IT to link your account.",
  export_shorter_period: "Export a shorter period from your calendar and import that file.",
  choose_ics_file: "Choose the .ics file that your calendar program exported.",
  try_again: "Try again.",
  reconnect_calendar: "Connect Google Calendar again and allow access.",
  try_again_later: "Try again later.",
  ask_it: "Ask IT to check it.",
};

/** Why the last calendar file was refused and what to do, or null when the last import worked. */
export const importFailure = (src: SourceInfo) =>
  src.last_error_code &&
  [
    SYNC_ERRORS[src.last_error_code],
    "Nothing was changed.",
    src.recovery_action && RECOVERY[src.recovery_action],
    "Importing again adds no meeting twice.",
  ]
    .filter(Boolean)
    .join(" ");

const SKIP_REASONS: [keyof CalendarImportResult, string][] = [
  ["skipped_not_invited", "without your work email"],
  ["skipped_declined", "declined"],
  ["skipped_cancelled", "cancelled"],
  ["skipped_all_day", "all-day"],
  ["skipped_no_end", "with no end time"],
  ["skipped_invalid", "unreadable"],
  ["skipped_outside_period", "outside these weeks"],
];

export const importCounts = (r: CalendarImportResult, live = false) => {
  const reasons = SKIP_REASONS.filter(([key]) => r[key]);
  const skipped = reasons.reduce((sum, [key]) => sum + (r[key] ?? 0), 0);
  return (
    `${r.imported} new, ${r.updated} ${live ? "updated or withdrawn" : "updated"}, ${r.unchanged} unchanged, ${skipped} skipped` +
    (skipped ? ` (${reasons.map(([key, why]) => `${r[key]} ${live && key === "skipped_not_invited" ? "without other guests" : why}`).join(", ")}).` : ".")
  );
};
