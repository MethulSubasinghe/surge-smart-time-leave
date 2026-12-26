import React, { useCallback, useEffect, useState } from "react";
import { Clock, Plus, Send, Upload, X } from "lucide-react";
import { useAuth } from "../auth/AuthContext";
import { ApiError, apiRequest } from "../../shared/api/client";
import { PlannedHoursTable } from "../../shared/components/PlannedHoursTable";
import { TimeOffRows } from "../../shared/components/TimeOffRows";
import { WeekPicker } from "../../shared/components/WeekPicker";
import { addDays, dateLabel, dayLabel, saturdayOf, todayInColombo, TZ, withReadableDates } from "../../shared/dates";
import { importCounts, importFailure } from "../../shared/sources";
import type {
  CalendarImportResult,
  Evidence,
  EvidenceMatchStatus,
  EvidenceNote,
  MyAllocation,
  ProjectBrief,
  SourceInfo,
  Timesheet,
  TimesheetDay,
  TimesheetLine,
  TimesheetStatus,
  TimesheetSubmitProblems,
  VarianceQuestion,
} from "../../shared/types";

const timeLabel = (iso: string) =>
  new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: TZ });
const whenLabel = (iso: string) =>
  new Date(iso).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", timeZone: TZ }) +
  ` ${timeLabel(iso)}`;

const LINE_TYPE_SUGGESTIONS = [
  "knowledge transfer",
  "training",
  "internal meeting",
  "client meeting",
  "research",
  "admin",
];

const FLAG_LABELS: Record<string, string> = {
  did_you_attend: "did you attend?",
  weak: "weak",
  overlap: "overlap",
  estimate: "estimate",
  overtime: "Overtime",
};

const DAY_PROBLEM_LABELS: Record<string, string> = {
  over_cap: "Over the day's hours",
  unanswered_meeting: "Answer the meeting question",
  unassigned: "Hours left unassigned",
  leave_changed: "Leave or a holiday changed",
  overtime_on_leave: "Overtime on a full day of leave",
  over_total: "Too many hours with overtime",
};

const STATUS_LABELS: Record<TimesheetStatus, string> = {
  draft: "Draft",
  submitted: "Submitted",
  pm_approved: "Project manager approved",
  approved: "Approved",
  returned: "Returned",
};

const MATCH_LABELS: Record<EvidenceMatchStatus, string> = {
  matched: "Matched",
  needs_project: "Needs a project",
  ambiguous: "More than one project fits",
  dismissed: "Dismissed",
  internal: "Internal",
};

const sourceLabel = (ln: TimesheetLine) =>
  ln.source === "manual"
    ? "manual"
    : ln.status === "edited" && ln.was_hours != null
    ? `edited (was ${ln.was_hours}h)`
    : SOURCE_LABELS[ln.source];

const SOURCE_LABELS = {
  github: "from GitHub",
  jira: "from Jira",
  calendar: "from calendar",
  app: "from app activity",
} as const;

// How the suggested hours were worked out (backend: timesheets/suggestions.py).
const HOW_COUNTED = {
  github: "Work less than 2 hours apart counts as one session, starting 30 minutes before the first item. Rounded to 15 minutes.",
  jira: "Time the ticket stayed In Progress between 9:00 and 17:00, without lunch (12:00–12:30), or a session of other ticket moves. Rounded to 15 minutes.",
  calendar: "The length of the meeting, rounded to 15 minutes.",
  app: "Actions less than 2 hours apart count as one session, starting 30 minutes before the first. Rounded to 15 minutes.",
} as const;

const NOTE_LABELS: Record<EvidenceNote, string> = {
  too_short: "No hours: less than 8 minutes of it count, so it rounds to 0.",
  outside_hours: "No hours: outside 9:00–17:00 or during lunch (12:00–12:30).",
  overlap: "No hours: this time is already counted in another line.",
  in_block: "No extra hours: done while a ticket on this project was In Progress.",
  day_full: "No hours: the day's limit is already reached.",
  weekend: "No hours: weekends have no daily hours.",
  not_attending: "No hours: the meeting was declined or cancelled.",
  covered: "Not added: you already answered for this work in another line.",
  locked: "Not on a line: a submitted timesheet no longer changes.",
  on_leave: "No hours: you were on approved leave.",
  holiday: "No hours: it was a public holiday.",
};

const smallButton =
  "rounded-full border border-neutral-200 px-2.5 py-1 text-[11px] font-semibold text-neutral-700 hover:border-[#171717] hover:text-[#171717] transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed";
const inputClass =
  "w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs focus:outline-none focus:border-[#171717]";

const MAX_DAY_HOURS = 12; // normal hours plus overtime (backend: timesheets/service.py)

// Most normal hours plus overtime on a day: less with leave, 0 on a full day of leave. A holiday takes nothing off.
const overtimeLimit = (d: TimesheetDay, sheet: Timesheet) => {
  const leave = (sheet.time_off ?? [])
    .filter((o) => o.day === d.day && o.kind === "leave")
    .reduce((sum, o) => sum + o.hours, 0);
  return leave > 0 && d.cap_hours === 0 ? 0 : Math.max(MAX_DAY_HOURS - leave, 0);
};

const overtimeProblem = (d: TimesheetDay, sheet: Timesheet) => {
  if (!d.overtime_hours) return null;
  const limit = overtimeLimit(d, sheet);
  if (limit === 0) return "overtime_on_leave";
  return d.total_hours + d.overtime_hours > limit ? "over_total" : null;
};

// Whether a flag of a refused submit is still true of the reloaded sheet, which can have new suggestions.
const stillTrue = (flag: string, day: string, sheet: Timesheet) => {
  const d = sheet.days.find((x) => x.day === day);
  if (flag === "over_cap") return !!d && d.total_hours > d.cap_hours;
  if (flag === "unassigned") return !!d && d.total_hours < d.cap_hours;
  if (flag === "overtime_on_leave" || flag === "over_total") return !!d && overtimeProblem(d, sheet) === flag;
  if (flag === "unanswered_meeting")
    return sheet.groups.some((g) =>
      g.lines.some((ln) => ln.day === day && ln.status === "suggested" && ln.flags.includes("did_you_attend"))
    );
  return true;
};

const EMPTY_FORM = { project_id: "", type: "", day: "", hours: "", note: "", overtime: false };

// One sheet request at a time. The first can be syncing the live calendar, and a second one would not wait for that
// and return the week without the new meetings. Skipped (null) when the page has moved on meanwhile.
let lastSheetRequest: Promise<unknown> = Promise.resolve();
const requestSheet = (weekStart: string, isLive: () => boolean) => {
  const request = lastSheetRequest.then(() =>
    isLive() ? apiRequest<Timesheet>(`/api/timesheets/me?week_start=${weekStart}`) : null
  );
  lastSheetRequest = request.catch(() => null); // a failed one does not stop the next
  return request;
};

const readCalendarSource = () =>
  apiRequest<SourceInfo[]>("/api/integrations/sources/me")
    .then((sources) => sources.find((s) => s.source === "calendar"))
    .catch(() => undefined);

export const MyTimesheetPage: React.FC = () => {
  const { user } = useAuth();
  const today = todayInColombo();
  const [weekStart, setWeekStart] = useState(() => saturdayOf(today));
  const [sheet, setSheet] = useState<Timesheet | null>(null);
  const [evidence, setEvidence] = useState<Evidence[]>([]);
  const [myProjects, setMyProjects] = useState<ProjectBrief[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setBusy] = useState(false);
  const busy = saving || loading; // block actions on a sheet that is being replaced
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [dayProblems, setDayProblems] = useState<Record<string, string[]>>({});
  const [editing, setEditing] = useState<{ id: string; value: string; reason?: string } | null>(null);
  const [acknowledge, setAcknowledge] = useState(false);
  // Projects the last submit asked a reason for. The text outlives the questions, so an edit does not lose it.
  const [questions, setQuestions] = useState<VarianceQuestion[]>([]);
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [nextWeekPlan, setNextWeekPlan] = useState<MyAllocation[]>([]);
  const [showAdd, setShowAdd] = useState(false);
  const [form, setForm] = useState(EMPTY_FORM);
  const [assignChoice, setAssignChoice] = useState<Record<string, string>>({});
  const [openEvidence, setOpenEvidence] = useState<string | null>(null);

  // Returns the sheet it showed, or null. isLive lets the week effect drop a response that arrives after the user moved to another week.
  const loadData = useCallback(async (isLive: () => boolean = () => true) => {
    setLoading(true);
    setError(null);
    try {
      const friday = addDays(weekStart, 6);
      const onDate = friday < today ? friday : today;
      const sheetRequest = requestSheet(weekStart, isLive);
      const [ts, ev, mine, next] = await Promise.all([
        sheetRequest,
        // After the sheet: opening it can sync the live calendar, which adds evidence.
        sheetRequest.then((s) => s && apiRequest<Evidence[]>(`/api/integrations/evidence?week_start=${weekStart}`)),
        // null falls back to the projects already on the sheet
        apiRequest<ProjectBrief[]>(`/api/projects/mine?on_date=${onDate}`).catch(() => null),
        // The week buttons stop at this week, so next week's plan is shown here. Extra information: never blocks the page.
        apiRequest<MyAllocation[]>(`/api/me/allocations?week_start=${addDays(saturdayOf(today), 7)}`).catch(() => []),
      ]);
      if (!isLive() || !ts || !ev) return null;
      setSheet(ts);
      setEvidence(ev);
      setMyProjects(mine);
      setNextWeekPlan(next);
      return ts;
    } catch (err) {
      if (isLive()) setError(err instanceof ApiError ? err.detail : "Unable to load your timesheet.");
      return null;
    } finally {
      if (isLive()) setLoading(false);
    }
  }, [weekStart, today]);

  useEffect(() => {
    let live = true;
    void loadData(() => live);
    return () => {
      live = false;
    };
  }, [loadData]);

  useEffect(() => {
    setAcknowledge(false);
    setQuestions([]);
    setReasons({});
  }, [weekStart]);

  const run = async (action: () => Promise<void>, failMessage: string) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    setDayProblems({}); // any change makes the last submit's day flags and questions stale
    setQuestions([]);
    try {
      await action();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : failMessage);
    } finally {
      setBusy(false);
    }
  };

  const patchLine = (id: string, body: { hours?: number; note?: string; status?: "confirmed" | "removed" }) =>
    run(async () => {
      setSheet(
        await apiRequest<Timesheet>(`/api/timesheets/lines/${id}`, {
          method: "PATCH",
          body: JSON.stringify(body),
        })
      );
      setEditing(null);
    }, "Failed to update the line.");

  const saveHours = (e: React.FormEvent) => {
    e.preventDefault();
    if (editing) void patchLine(editing.id, { hours: Number(editing.value), note: editing.reason?.trim() });
  };

  const addLine = (e: React.FormEvent) => {
    e.preventDefault();
    if (!sheet) return;
    void run(async () => {
      setSheet(
        await apiRequest<Timesheet>(`/api/timesheets/${sheet.id}/lines`, {
          method: "POST",
          body: JSON.stringify({
            project_id: form.project_id || null,
            type: form.type.trim(),
            day: form.day,
            hours: Number(form.hours),
            note: form.note.trim(),
            overtime: form.overtime,
          }),
        })
      );
      setShowAdd(false);
      setNotice("Line added.");
    }, "Failed to add the line.");
  };

  // Typed now, else the reason given before the sheet was returned.
  const reasonFor = (projectId: string) =>
    reasons[projectId] ?? sheet?.allocations?.find((p) => p.project_id === projectId)?.variance_reason ?? "";

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!sheet) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setSheet(
        await apiRequest<Timesheet>(`/api/timesheets/${sheet.id}/submit`, {
          method: "POST",
          body: JSON.stringify({
            acknowledge_under_cap: acknowledge,
            // Everything typed, since a line edit clears the questions; the server ignores reasons it does not need.
            variance_reasons: {
              ...reasons,
              ...Object.fromEntries(questions.map((q) => [q.project_id, reasonFor(q.project_id)])),
            },
          }),
        })
      );
      setDayProblems({});
      setQuestions([]);
      setNotice("Timesheet submitted for approval.");
    } catch (err) {
      const problems = err instanceof ApiError ? (err.body as TimesheetSubmitProblems | undefined) : undefined;
      const flagged = Array.isArray(problems?.days) ? problems.days : [];
      const changed = flagged.filter((d) => d.flags.includes("leave_changed"));
      const asked = problems?.projects;
      if (Array.isArray(asked)) {
        // The server names only projects still without a reason, so keep the boxes already filled in.
        setQuestions([...questions.filter((q) => !asked.some((a) => a.project_id === q.project_id)), ...asked]);
      }
      const refused = err instanceof ApiError ? err.detail : "Failed to submit the timesheet.";
      if (flagged.length > 0) {
        // Leave may have been approved since the page opened, so the flags could be about hours not shown here.
        const fresh = await loadData(); // keeps the typed reasons
        // The tick was about the hours shown before.
        const ticked = acknowledge && (!fresh || JSON.stringify(fresh.days) === JSON.stringify(sheet.days));
        setAcknowledge(ticked);
        const shown = flagged
          .map((d) => [d.day, d.flags.filter((f) => !fresh || stillTrue(f, d.day, fresh))] as const)
          .filter(([, flags]) => flags.length > 0);
        setDayProblems(Object.fromEntries(shown));
        const text = changed.length === 0 ? refused :
          `Leave or a holiday changed ${changed.map((d) => dateLabel(d.day)).join(", ")} after you opened this page. ` +
          "The week is now up to date. Check it, then submit again." +
          (shown.some(([, flags]) => flags.some((f) => f !== "leave_changed")) ? " Fix the flagged days too." : "") +
          (!ticked && fresh?.days.some((d) => d.total_hours < d.cap_hours)
            ? " Tick the short days box if those days are correct."
            : "") +
          (asked?.length ? " Give the reasons asked for below." : "");
        setError((loadFailed) => loadFailed ?? text);
        return;
      }
      if (Array.isArray(problems?.days)) setDayProblems({});
      setError(refused);
    } finally {
      setBusy(false);
    }
  };

  const assignEvidence = (id: string, body: { project_id: string } | { dismiss: true } | { internal: true }) =>
    run(async () => {
      await apiRequest<Evidence>(`/api/integrations/evidence/${id}/assign`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      await loadData();
    }, "Failed to update the evidence.");

  // before: the calendar source as it was before this upload.
  const importProblem = async (err: unknown, before: SourceInfo | undefined) => {
    if (!(err instanceof ApiError) || [500, 502, 504].includes(err.status))
      return "The import got no clear answer, so it may or may not have finished. Import the file again: no meeting is added twice.";
    const after = await readCalendarSource();
    // An unchanged attempt time means that this failure was not saved: the saved reason is an older one.
    const failure = before && after && after.last_attempt_at !== before.last_attempt_at ? importFailure(after) : null;
    return `Calendar not imported. ${failure ?? `${err.detail} Nothing was changed.`}`;
  };

  const importCalendar = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const data = new FormData();
    data.append("file", file);
    void run(async () => {
      const before = await readCalendarSource();
      let r: CalendarImportResult;
      try {
        r = await apiRequest<CalendarImportResult>("/api/integrations/calendar/import", { method: "POST", body: data });
      } catch (err) {
        const why = await importProblem(err, before);
        await loadData(); // another import may have added meetings; it clears the error, so set it after
        setError(why);
        return;
      }
      await loadData();
      setNotice(
        `Calendar imported: ${importCounts(r)}` +
          (r.skipped_not_invited ? ` Only meetings that include ${user?.email ?? "your work email"} are counted.` : "")
      );
    }, "Failed to import the calendar file.");
  };

  const editable = sheet?.status === "draft" || sheet?.status === "returned";
  const sheetProjects = (sheet?.groups ?? [])
    .filter((g) => g.project_id !== null)
    .map((g) => ({ id: g.project_id as string, name: g.name }));
  const projectOptions = myProjects ?? sheetProjects;
  const projectName = (id: string | null) =>
    [...projectOptions, ...sheetProjects].find((p) => p.id === id)?.name ?? "a project";
  const days = sheet?.days ?? [];
  const weekTotal = days.reduce((sum, d) => sum + d.total_hours, 0);

  const isIntern = user?.employment_type === "intern"; // the server refuses their overtime

  // Weekends, full days off (cap 0) and future days cannot take normal hours. Overtime also fits on weekends and holidays.
  const canLog = (d: TimesheetDay, overtime: boolean) =>
    d.day <= today && (overtime && sheet ? overtimeLimit(d, sheet) : d.cap_hours) > 0;

  const overAfterTimeOff = editable
    ? days.filter(
        (d) =>
          (d.total_hours > d.cap_hours || overtimeProblem(d, sheet)) && sheet.time_off?.some((o) => o.day === d.day)
      )
    : [];

  const openAddForm = () => {
    const openDays = days.filter((d) => canLog(d, false)).map((d) => d.day);
    setForm({ ...EMPTY_FORM, day: openDays[openDays.length - 1] ?? "" });
    setError(null);
    setShowAdd(true);
  };

  return (
    <div className="space-y-6">
      {/* Header + week picker */}
      <div className="bg-white rounded-2xl border border-neutral-200/90 p-6 sm:p-7 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div className="flex items-start gap-4">
          <span className="w-1.5 self-stretch rounded-full bg-[#E91D27] shrink-0" />
          <div>
            <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-[0.14em] text-[#E91D27] mb-1">
              <Clock className="w-3.5 h-3.5" />
              Weekly timesheet
            </div>
            <h1 className="font-display text-2xl font-extrabold text-[#171717]">My timesheet</h1>
            <p className="text-sm text-neutral-500 mt-1 max-w-2xl">
              Check the hours suggested from your activity, add anything missing, then submit the week
              (Saturday to Friday). Today is {dayLabel(today)}.
            </p>
            {nextWeekPlan.length > 0 && (
              <p className="text-sm text-neutral-700 mt-1 max-w-2xl">
                Planned for next week: {nextWeekPlan.map((p) => `${p.project_name} ${p.hours}h`).join(", ")}.
              </p>
            )}
          </div>
        </div>

        {/* The fieldset stops a week switch while a save is on its way. */}
        <fieldset disabled={saving} className="min-w-0 lg:shrink-0">
          <legend className="sr-only">Week</legend>
          <WeekPicker weekStart={weekStart} onChange={setWeekStart} />
        </fieldset>
      </div>

      {/* Feedback Alerts */}
      {error && !showAdd && (
        <div role="alert" className="rounded-xl bg-red-50 border border-red-200 px-4 py-3 text-sm text-[#E91D27] flex items-center justify-between gap-3">
          <span>{withReadableDates(error)}</span>
          <button type="button" aria-label="Dismiss error" onClick={() => setError(null)} className="cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}
      {notice && (
        <div role="status" className="rounded-xl bg-emerald-50 border border-emerald-200 px-4 py-3 text-sm text-emerald-800 flex items-center justify-between gap-3">
          <span>{notice}</span>
          <button type="button" aria-label="Dismiss message" onClick={() => setNotice(null)} className="cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* A failed load for another week must not leave the old week's sheet on screen. */}
      {!sheet || (!loading && sheet.week_start !== weekStart) ? (
        <div className="bg-white rounded-2xl border border-neutral-200/90 p-10 text-center text-sm text-neutral-500">
          {loading ? "Loading timesheet..." : "No timesheet to show."}
        </div>
      ) : (
        <div aria-busy={loading} className={`space-y-6 transition-opacity ${loading ? "opacity-60" : ""}`}>
          {/* Status strip */}
          <div className="bg-white rounded-2xl border border-neutral-200/90 p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3 text-xs">
              <span className="font-semibold px-2.5 py-0.5 rounded-full bg-neutral-100 text-[#171717]">
                {STATUS_LABELS[sheet.status]}
              </span>
              <span className="text-neutral-500">
                Week total <span className="font-semibold text-[#171717] tabular-nums">{weekTotal}h</span>
                {sheet.overtime_hours > 0 && (
                  <>
                    {" "}normal hours, plus{" "}
                    <span className="font-semibold text-[#171717] tabular-nums">{sheet.overtime_hours}h</span> overtime
                  </>
                )}
              </span>
              {!editable && <span className="text-neutral-500">This timesheet is read-only, so new activity is not added to it.</span>}
              {loading && (
                <span role="status" className="text-neutral-500">
                  Refreshing...
                </span>
              )}
            </div>
            {editable && (
              <button
                type="button"
                onClick={openAddForm}
                disabled={busy}
                className="inline-flex items-center justify-center gap-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-5 py-2.5 transition-colors cursor-pointer disabled:opacity-50"
              >
                <Plus className="w-4 h-4" />
                Add a line
              </button>
            )}
          </div>

          {sheet.status === "returned" && sheet.return_reason && (
            <div className="rounded-xl bg-amber-50 border border-amber-200 px-4 py-3 text-sm text-amber-800">
              Returned for changes: {sheet.return_reason}
            </div>
          )}

          {overAfterTimeOff.length > 0 && (
            <div className="rounded-xl bg-amber-50 border border-amber-200 px-4 py-3 text-sm text-amber-800">
              <p>Some days have more hours than your time off leaves for work. Edit or remove lines on these days:</p>
              <ul className="list-disc pl-5">
                {overAfterTimeOff.map((d) => (
                  <li key={d.day}>
                    {dayLabel(d.day)}:{" "}
                    {d.total_hours > d.cap_hours ? (
                      <>
                        {d.total_hours}h on your lines,{" "}
                        {d.cap_hours === 0 ? "but it is a full day off" : `at most ${d.cap_hours}h possible`}
                      </>
                    ) : overtimeLimit(d, sheet) === 0 ? (
                      `${d.overtime_hours}h of overtime, but it is a full day of leave`
                    ) : (
                      `${d.total_hours + d.overtime_hours}h with overtime, at most ${overtimeLimit(d, sheet)}h possible`
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* Week grid. relative keeps its sr-only header inside the scroller; without it the page itself scrolls sideways. */}
          <div className="relative bg-white rounded-2xl border border-neutral-200/90 overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="text-neutral-500">
                  <th scope="col" className="text-left font-semibold px-4 py-3 min-w-56">Line</th>
                  {days.map((d) => (
                    <th
                      key={d.day}
                      scope="col"
                      className={`font-semibold px-2 py-3 text-center align-top min-w-16 ${
                        dayProblems[d.day] ? "bg-red-50 text-[#E91D27]" : ""
                      }`}
                    >
                      {dayLabel(d.day)}
                      {d.day === today && <div className="mt-1 text-[10px] font-bold uppercase text-[#E91D27]">Today</div>}
                      {dayProblems[d.day]?.map((f) => (
                        <div key={f} className="mt-1 text-[10px] font-semibold leading-tight">
                          {DAY_PROBLEM_LABELS[f] ?? f}
                        </div>
                      ))}
                    </th>
                  ))}
                  <th scope="col" className="text-right font-semibold px-4 py-3">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>

              {sheet.groups.map((g) => {
                return (
                  <tbody key={g.project_id ?? "internal"} className="border-t border-neutral-200">
                    <tr className="bg-neutral-50">
                      <th scope="rowgroup" colSpan={days.length + 2} className="text-left px-4 py-2 font-bold text-[#171717]">
                        {g.name}
                      </th>
                    </tr>
                    {g.lines.length === 0 && (
                      <tr>
                        <td colSpan={days.length + 2} className="px-4 py-2 text-neutral-400">
                          No lines.
                        </td>
                      </tr>
                    )}
                    {g.lines.map((ln) => {
                      const isEditing = editing?.id === ln.id;
                      const askAttend = ln.status === "suggested" && ln.flags.includes("did_you_attend");
                      const removed = ln.status === "removed";
                      return (
                        <tr key={ln.id} className="border-t border-neutral-100">
                          <td className={`px-4 py-2 align-top ${removed ? "opacity-50" : ""}`}>
                            <div className="font-semibold text-[#171717]">{ln.type}</div>
                            <div className="flex flex-wrap gap-1 mt-1">
                              <span className="text-[10px] px-1.5 py-0.5 rounded bg-neutral-100 text-neutral-600">
                                {sourceLabel(ln)}
                              </span>
                              {removed ? (
                                <span className="text-[10px] px-1.5 py-0.5 rounded bg-neutral-100 text-neutral-600">
                                  removed
                                </span>
                              ) : (
                                ln.status !== "suggested" && ln.source !== "manual" && (
                                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-emerald-50 text-emerald-700">
                                    confirmed
                                  </span>
                                )
                              )}
                              {ln.flags.map((f) => (
                                <span key={f} className="text-[10px] px-1.5 py-0.5 rounded bg-amber-50 text-amber-800 border border-amber-200">
                                  {FLAG_LABELS[f] ?? f}
                                </span>
                              ))}
                            </div>
                            {isEditing && ln.overtime ? (
                              <label className="block mt-2 font-semibold text-neutral-700">
                                Reason for overtime *
                                <textarea
                                  form={`edit-${ln.id}`}
                                  rows={3}
                                  autoFocus
                                  required
                                  minLength={3}
                                  maxLength={500}
                                  value={editing.reason}
                                  onChange={(e) => setEditing({ ...editing, reason: e.target.value })}
                                  onKeyDown={(e) => e.key === "Escape" && setEditing(null)}
                                  className={`${inputClass} mt-1 font-normal`}
                                />
                              </label>
                            ) : (
                              ln.note && (
                                <div className="text-neutral-500 mt-1">
                                  {ln.overtime && "Reason: "}
                                  {ln.note}
                                </div>
                              )
                            )}
                            {ln.evidence_ids.length > 0 && (
                              <button
                                type="button"
                                aria-expanded={openEvidence === ln.id}
                                aria-controls={`line-evidence-${ln.id}`}
                                onClick={() => setOpenEvidence(openEvidence === ln.id ? null : ln.id)}
                                className="mt-1 text-[11px] font-semibold text-neutral-600 underline hover:text-[#171717] cursor-pointer"
                              >
                                {openEvidence === ln.id ? "Hide" : "Show"} evidence ({ln.evidence_ids.length})
                              </button>
                            )}
                            {openEvidence === ln.id && (
                              <ul id={`line-evidence-${ln.id}`} className="mt-1 space-y-1">
                                {ln.source !== "manual" && <li className="text-neutral-500">{HOW_COUNTED[ln.source]}</li>}
                                {evidence
                                  .filter((ev) => ln.evidence_ids.includes(ev.id))
                                  .map((ev) => (
                                    <li key={ev.id} className="text-neutral-600">
                                      <span className="font-semibold capitalize">{ev.source}</span>
                                      <span className="tabular-nums"> · {whenLabel(ev.occurred_at)}</span>
                                      {ev.detail && <span> · {ev.detail}</span>}
                                    </li>
                                  ))}
                              </ul>
                            )}
                          </td>
                          {days.map((d) => (
                            <td key={d.day} className={`px-2 py-2 text-center tabular-nums align-top ${removed ? "opacity-50" : ""}`}>
                              {d.day !== ln.day ? null : isEditing ? (
                                <form id={`edit-${ln.id}`} onSubmit={saveHours}>
                                  <input
                                    type="number"
                                    step={0.25}
                                    min={0}
                                    max={ln.overtime ? MAX_DAY_HOURS : 24}
                                    required
                                    autoFocus={!ln.overtime}
                                    aria-label={`Hours for ${ln.type} on ${dayLabel(ln.day)}`}
                                    value={editing.value}
                                    onChange={(e) => setEditing({ ...editing, value: e.target.value })}
                                    onKeyDown={(e) => e.key === "Escape" && setEditing(null)}
                                    className="w-16 rounded-lg border border-neutral-300 px-1.5 py-1 text-xs text-center focus:outline-none focus:border-[#171717]"
                                  />
                                </form>
                              ) : (
                                <span className={`font-semibold text-[#171717] ${removed ? "line-through" : ""}`}>{ln.hours}</span>
                              )}
                            </td>
                          ))}
                          <td className="px-4 py-2 text-right whitespace-nowrap align-top">
                            {editable && (
                              <div className="inline-flex gap-1.5">
                                {isEditing ? (
                                  <>
                                    <button type="submit" form={`edit-${ln.id}`} disabled={busy} className={smallButton}>
                                      Save
                                    </button>
                                    <button type="button" onClick={() => setEditing(null)} className={smallButton}>
                                      Cancel
                                    </button>
                                  </>
                                ) : removed ? (
                                  <button type="button" disabled={busy} onClick={() => void patchLine(ln.id, { status: "confirmed" })} className={smallButton}>
                                    Restore
                                  </button>
                                ) : askAttend ? (
                                  <>
                                    <button type="button" disabled={busy} onClick={() => void patchLine(ln.id, { status: "confirmed" })} className={smallButton}>
                                      Yes, attended
                                    </button>
                                    <button type="button" disabled={busy} onClick={() => void patchLine(ln.id, { status: "removed" })} className={smallButton}>
                                      No
                                    </button>
                                  </>
                                ) : (
                                  <>
                                    {ln.status === "suggested" && (
                                      <button type="button" disabled={busy} onClick={() => void patchLine(ln.id, { status: "confirmed" })} className={smallButton}>
                                        Confirm
                                      </button>
                                    )}
                                    <button type="button" disabled={busy} onClick={() => setEditing({ id: ln.id, value: String(ln.hours), reason: ln.overtime ? ln.note : undefined })} className={smallButton}>
                                      {ln.overtime ? "Edit overtime" : "Edit hours"}
                                    </button>
                                    <button type="button" disabled={busy} onClick={() => void patchLine(ln.id, { status: "removed" })} className={smallButton}>
                                      Remove
                                    </button>
                                  </>
                                )}
                              </div>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                );
              })}

              <TimeOffRows timeOff={sheet.time_off} days={days.map((d) => d.day)} actionsColumn />

              <tfoot className="border-t-2 border-neutral-200">
                <tr>
                  <th scope="row" className="text-left px-4 py-2 font-bold text-[#171717]">Day total / cap</th>
                  {days.map((d) => (
                    <td
                      key={d.day}
                      className={`px-2 py-2 text-center tabular-nums ${
                        d.total_hours > d.cap_hours ? "text-[#E91D27] font-bold" : "text-[#171717]"
                      }`}
                    >
                      {d.total_hours} / {d.cap_hours}
                    </td>
                  ))}
                  <td className="px-4 py-2 text-right font-bold tabular-nums">{weekTotal}h</td>
                </tr>
                {sheet.overtime_hours > 0 && (
                  <tr>
                    <th scope="row" className="text-left px-4 py-2 font-bold text-[#171717]">
                      Overtime <span className="font-normal text-neutral-500">(not in the day total)</span>
                    </th>
                    {days.map((d) => (
                      <td
                        key={d.day}
                        className={`px-2 py-2 text-center tabular-nums ${
                          overtimeProblem(d, sheet) ? "text-[#E91D27] font-bold" : "text-[#171717]"
                        }`}
                      >
                        {d.overtime_hours || "–"}
                      </td>
                    ))}
                    <td className="px-4 py-2 text-right font-bold tabular-nums">{sheet.overtime_hours}h</td>
                  </tr>
                )}
                <tr className="bg-amber-50">
                  <th scope="row" className="text-left px-4 py-2 font-bold text-amber-800">Unassigned</th>
                  {days.map((d) => (
                    <td
                      key={d.day}
                      className={`px-2 py-2 text-center tabular-nums ${
                        d.unassigned_hours > 0 ? "font-bold text-amber-800" : "text-neutral-400"
                      }`}
                    >
                      {d.unassigned_hours > 0 ? d.unassigned_hours : "–"}
                    </td>
                  ))}
                  <td />
                </tr>
              </tfoot>
            </table>
          </div>

          {sheet.allocations?.some((p) => p.allocated_hours !== null) && (
            <section
              aria-labelledby="planned-hours-title"
              className="bg-white rounded-2xl border border-neutral-200/90 overflow-x-auto pb-2"
            >
              <h2 id="planned-hours-title" className="font-display text-base font-bold text-[#171717] px-4 pt-4 pb-1">
                Planned and actual hours
              </h2>
              <PlannedHoursTable projects={sheet.allocations} withOvertime={sheet.overtime_hours > 0} />
            </section>
          )}

          {/* Submit */}
          {editable && (
            <form onSubmit={submit} className="bg-white rounded-2xl border border-neutral-200/90 p-4 space-y-4">
              {questions.length > 0 && (
                <div className="space-y-3">
                  <p className="text-xs text-neutral-700">
                    These projects differ from the planned hours. Say why for your approver, then submit again.
                  </p>
                  {questions.map((q, i) => (
                    <label key={q.project_id} className="block text-xs font-semibold text-neutral-700">
                      Reason for {q.name} (planned {q.allocated}h, actual {q.actual}h)
                      <textarea
                        rows={2}
                        autoFocus={i === 0}
                        maxLength={500}
                        value={reasonFor(q.project_id)}
                        onChange={(e) => setReasons({ ...reasons, [q.project_id]: e.target.value })}
                        className={`${inputClass} mt-1 font-normal`}
                      />
                    </label>
                  ))}
                </div>
              )}
              <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                <label className="flex items-center gap-2 text-xs text-neutral-700 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={acknowledge}
                    onChange={(e) => setAcknowledge(e.target.checked)}
                    className="w-4 h-4 accent-[#171717]"
                  />
                  Acknowledge short days (some days are under my daily hours and that is correct)
                </label>
                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex items-center justify-center gap-2 rounded-full bg-[#E91D27] hover:bg-[#171717] text-white text-xs font-semibold px-5 py-2.5 transition-colors cursor-pointer disabled:opacity-50"
                >
                  <Send className="w-4 h-4" />
                  Submit timesheet
                </button>
              </div>
            </form>
          )}

          {/* Evidence panel */}
          <div className="bg-white rounded-2xl border border-neutral-200/90 overflow-hidden">
            <div className="p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 border-b border-neutral-200">
              <div>
                <h2 className="font-display text-base font-bold text-[#171717]">This week's evidence</h2>
                <p className="text-xs text-neutral-500 mt-0.5">
                  Only you see these details. Place unmatched items on a project, mark them Internal or dismiss them.
                  Calendar files count only meetings that include your work email.
                </p>
              </div>
              <label className={`${smallButton} inline-flex items-center gap-1.5 focus-within:ring-2 focus-within:ring-[#171717]`}>
                <Upload className="w-3.5 h-3.5" />
                Import calendar (.ics)
                <input
                  type="file"
                  accept=".ics,text/calendar"
                  disabled={busy}
                  onChange={importCalendar}
                  className="sr-only"
                />
              </label>
            </div>

            {evidence.length === 0 ? (
              <div className="p-8 text-center text-xs text-neutral-500">No evidence for this week.</div>
            ) : (
              <div className="relative overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="text-neutral-500 border-b border-neutral-100">
                      <th scope="col" className="text-left font-semibold px-4 py-2">Source</th>
                      <th scope="col" className="text-left font-semibold px-4 py-2">Time</th>
                      <th scope="col" className="text-left font-semibold px-4 py-2">Detail</th>
                      <th scope="col" className="text-left font-semibold px-4 py-2">Project</th>
                      <th scope="col" className="text-right font-semibold px-4 py-2">
                        <span className="sr-only">Actions</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {evidence.map((ev) => {
                      const open = ev.match_status === "needs_project" || ev.match_status === "ambiguous";
                      const choice = assignChoice[ev.id] ?? "";
                      return (
                        <tr key={ev.id} className="border-t border-neutral-100 align-top">
                          <td className="px-4 py-2 whitespace-nowrap">
                            <span className="font-semibold text-[#171717] capitalize">{ev.source}</span>
                            <span className="text-neutral-500"> · {ev.event_type.replace("_", " ")}</span>
                            {ev.is_demo && (
                              <span className="ml-1.5 text-[10px] px-1.5 py-0.5 rounded bg-neutral-100 text-neutral-600">
                                demo
                              </span>
                            )}
                          </td>
                          <td className="px-4 py-2 whitespace-nowrap tabular-nums">
                            {whenLabel(ev.occurred_at)}
                            {ev.ends_at && ` – ${timeLabel(ev.ends_at)}`}
                          </td>
                          <td className="px-4 py-2 text-neutral-700">
                            {ev.detail}
                            {ev.resource_ref && <div className="text-neutral-400 font-mono">{ev.resource_ref}</div>}
                            {/* "?.": during a deploy this page can briefly talk to the previous API. */}
                            {sheet.evidence_notes?.[ev.id] && (
                              <div className="mt-0.5 text-amber-800">
                                {NOTE_LABELS[sheet.evidence_notes[ev.id]]}
                                {sheet.evidence_notes[ev.id] === "weekend" && editable && !isIntern && " Add overtime if you worked."}
                              </div>
                            )}
                          </td>
                          <td className="px-4 py-2 whitespace-nowrap">
                            {ev.match_status === "matched" ? (
                              projectName(ev.project_id)
                            ) : (
                              <span className={open ? "text-amber-800 font-semibold" : "text-neutral-400"}>
                                {MATCH_LABELS[ev.match_status]}
                              </span>
                            )}
                          </td>
                          <td className="px-4 py-2 text-right whitespace-nowrap">
                            {open && (
                              <div className="inline-flex items-center gap-1.5">
                                {projectOptions.length > 0 && (
                                  <>
                                    <select
                                      aria-label="Project for this evidence"
                                      value={choice}
                                      onChange={(e) => setAssignChoice({ ...assignChoice, [ev.id]: e.target.value })}
                                      className="px-2 py-1 rounded-full border border-neutral-200 text-[11px] bg-white focus:outline-none focus:border-[#171717]"
                                    >
                                      <option value="">Choose project</option>
                                      {projectOptions.map((p) => (
                                        <option key={p.id} value={p.id}>
                                          {p.name}
                                        </option>
                                      ))}
                                    </select>
                                    <button
                                      type="button"
                                      disabled={busy || !choice}
                                      onClick={() => void assignEvidence(ev.id, { project_id: choice })}
                                      className={smallButton}
                                    >
                                      Assign
                                    </button>
                                  </>
                                )}
                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() => void assignEvidence(ev.id, { internal: true })}
                                  className={smallButton}
                                >
                                  Mark Internal
                                </button>
                                <button
                                  type="button"
                                  disabled={busy}
                                  onClick={() => void assignEvidence(ev.id, { dismiss: true })}
                                  className={smallButton}
                                >
                                  Dismiss
                                </button>
                              </div>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Manual line modal */}
      {showAdd && sheet && (
        <div className="fixed inset-0 z-50 bg-black/40 backdrop-blur-xs flex items-center justify-center p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="add-line-title"
            onKeyDown={(e) => e.key === "Escape" && setShowAdd(false)}
            className="bg-white rounded-2xl border border-neutral-200 max-w-xl w-full p-6 max-h-[90vh] overflow-y-auto shadow-xl"
          >
            <div className="flex items-center justify-between mb-4">
              <div>
                <h2 id="add-line-title" className="font-display text-lg font-bold text-[#171717]">
                  Add a line
                </h2>
                <p className="text-xs text-neutral-500 mt-0.5">
                  For work with no activity behind it, such as training or knowledge transfer.
                </p>
              </div>
              <button
                type="button"
                aria-label="Close"
                onClick={() => setShowAdd(false)}
                className="p-1.5 rounded-full hover:bg-neutral-100 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {error && (
              <div role="alert" className="rounded-xl bg-red-50 border border-red-200 p-3 text-xs text-[#E91D27] mb-4">
                {withReadableDates(error)}
              </div>
            )}

            <form onSubmit={addLine} className="space-y-4">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label htmlFor="line-project" className="block text-xs font-semibold text-neutral-700 mb-1">
                    Project
                  </label>
                  <select
                    id="line-project"
                    autoFocus
                    value={form.project_id}
                    onChange={(e) => setForm({ ...form, project_id: e.target.value })}
                    className={`${inputClass} bg-white`}
                  >
                    <option value="">Internal</option>
                    {projectOptions.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="line-type" className="block text-xs font-semibold text-neutral-700 mb-1">
                    Type *
                  </label>
                  <input
                    id="line-type"
                    type="text"
                    required
                    minLength={2}
                    maxLength={64}
                    list="line-type-suggestions"
                    placeholder="e.g. training"
                    value={form.type}
                    onChange={(e) => setForm({ ...form, type: e.target.value })}
                    className={inputClass}
                  />
                  <datalist id="line-type-suggestions">
                    {LINE_TYPE_SUGGESTIONS.map((t) => (
                      <option key={t} value={t} />
                    ))}
                  </datalist>
                </div>
                {!isIntern && (
                  <div className="sm:col-span-2 text-xs">
                    <label className="flex items-center gap-2 font-semibold text-neutral-700 cursor-pointer">
                      <input
                        type="checkbox"
                        aria-describedby="line-overtime-help"
                        checked={form.overtime}
                        onChange={(e) => {
                          const overtime = e.target.checked;
                          const day = days.some((d) => d.day === form.day && canLog(d, overtime)) ? form.day : "";
                          setForm({ ...form, overtime, day });
                        }}
                        className="w-4 h-4 accent-[#171717]"
                      />
                      Overtime
                    </label>
                    <p id="line-overtime-help" className="text-neutral-500 mt-1">
                      Overtime is work on top of your normal hours, also on a weekend or a holiday, and a day can have at
                      most {MAX_DAY_HOURS}h in total.
                    </p>
                  </div>
                )}
                <div>
                  <label htmlFor="line-day" className="block text-xs font-semibold text-neutral-700 mb-1">
                    Day *
                  </label>
                  <select
                    id="line-day"
                    required
                    value={form.day}
                    onChange={(e) => setForm({ ...form, day: e.target.value })}
                    className={`${inputClass} bg-white`}
                  >
                    <option value="" disabled>
                      Choose a day
                    </option>
                    {days.map((d) => (
                      <option key={d.day} value={d.day} disabled={!canLog(d, form.overtime)}>
                        {dayLabel(d.day)}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label htmlFor="line-hours" className="block text-xs font-semibold text-neutral-700 mb-1">
                    Hours *
                  </label>
                  <input
                    id="line-hours"
                    type="number"
                    required
                    step={0.25}
                    min={0.25}
                    max={form.overtime ? MAX_DAY_HOURS : 24}
                    value={form.hours}
                    onChange={(e) => setForm({ ...form, hours: e.target.value })}
                    className={inputClass}
                  />
                </div>
              </div>
              <div>
                <label htmlFor="line-note" className="block text-xs font-semibold text-neutral-700 mb-1">
                  {form.overtime ? "Reason for overtime *" : "Note"}
                </label>
                <textarea
                  id="line-note"
                  rows={2}
                  required={form.overtime}
                  minLength={form.overtime ? 3 : undefined}
                  maxLength={500}
                  value={form.note}
                  onChange={(e) => setForm({ ...form, note: e.target.value })}
                  className={inputClass}
                />
              </div>
              {projectOptions.length === 0 && (
                <p className="text-[11px] text-neutral-500">
                  You are not on a project this week, so hours go to Internal.
                </p>
              )}
              <div className="flex justify-end gap-2">
                <button type="button" onClick={() => setShowAdd(false)} className={smallButton}>
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex items-center gap-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-5 py-2 transition-colors cursor-pointer disabled:opacity-50"
                >
                  <Plus className="w-4 h-4" />
                  Add line
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
