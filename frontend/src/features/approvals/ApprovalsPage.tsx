import React, { Fragment, useCallback, useEffect, useState } from "react";
import { ClipboardCheck, X } from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { PlannedHoursTable } from "../../shared/components/PlannedHoursTable";
import { TimeOffRows } from "../../shared/components/TimeOffRows";
import { dateLabel, dayLabel, weekDays } from "../../shared/dates";
import type { Approval, ApprovalDecision, EvidencePresence } from "../../shared/types";
import { LeaveApprovals } from "./LeaveApprovals";

const FLAG_LABELS: Record<string, string> = {
  did_you_attend: "did you attend?",
  weak: "weak",
  overlap: "overlap",
  estimate: "estimate",
  overtime: "Overtime",
};

const STAGE_LABELS: Record<Approval["stage"], string> = {
  project: "Project manager",
  final: "Final",
};

// No groups means hours were planned but none logged: the names are then on the allocations.
const projectNames = (a: Approval) =>
  (a.groups.length > 0 ? a.groups : a.allocations ?? []).map((p) => p.name).join(", ") || "-";

const hoursApart = (normal: number, overtime: number) => `${normal}h normal, ${overtime}h overtime`;

const inputClass =
  "w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs focus:outline-none focus:border-[#171717]";
const smallButton =
  "rounded-full border border-neutral-200 px-3 py-1 font-semibold text-neutral-600 hover:border-[#171717] hover:text-[#171717] cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed";

export const ApprovalsPage: React.FC = () => {
  const [approvals, setApprovals] = useState<Approval[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [view, setView] = useState<"pending" | "approved">("pending");
  // One reason dialog serves both actions: Return (pending step) and Reopen (approved sheet).
  const [dialog, setDialog] = useState<{ approval: Approval; mode: "return" | "reopen" } | null>(null);
  const [reason, setReason] = useState("");
  const [dialogError, setDialogError] = useState<string | null>(null);

  // isLive drops a response that lands after the user switched Pending/Approved.
  const loadData = useCallback(async (isLive: () => boolean = () => true) => {
    setLoading(true);
    try {
      const data = await apiRequest<Approval[]>(`/api/timesheets/approvals?status=${view}`);
      if (isLive()) setApprovals(data);
    } catch (err) {
      if (isLive()) setError(err instanceof ApiError ? err.detail : "Unable to load approvals.");
    } finally {
      if (isLive()) setLoading(false);
    }
  }, [view]);

  const switchView = (v: "pending" | "approved") => {
    setView(v);
    setApprovals([]);
    setExpanded(null);
    setError(null);
    setNotice(null);
  };

  useEffect(() => {
    let live = true;
    void loadData(() => live);
    return () => {
      live = false;
    };
  }, [loadData]);

  const approve = async (a: Approval) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<ApprovalDecision>(`/api/timesheets/approvals/${a.id}/approve`, { method: "POST" });
      setNotice(`Approved ${a.employee_name}'s timesheet for the week of ${dateLabel(a.week_start)}.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to approve timesheet.");
    }
    await loadData(); // keep buttons disabled until the list no longer shows this step
    setBusy(false);
  };

  const openDialog = (a: Approval, mode: "return" | "reopen") => {
    setDialog({ approval: a, mode });
    setReason("");
    setDialogError(null);
  };

  const submitDialog = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!dialog) return;
    const { approval: a, mode } = dialog;
    const trimmed = reason.trim();
    if (!trimmed) {
      setDialogError(`A reason is required to ${mode} a timesheet.`);
      return;
    }
    setBusy(true);
    setDialogError(null);
    try {
      const url =
        mode === "return"
          ? `/api/timesheets/approvals/${a.id}/return`
          : `/api/timesheets/${a.timesheet_id}/reopen`;
      const res = await apiRequest<ApprovalDecision>(url, {
        method: "POST",
        body: JSON.stringify({ reason: trimmed }),
      });
      setNotice(
        mode === "return"
          ? `Returned ${a.employee_name}'s timesheet for changes.`
          : `Reopened ${a.employee_name}'s timesheet for the week of ${dateLabel(a.week_start)}. Status: ${res.timesheet_status}.`
      );
      setDialog(null);
      await loadData();
    } catch (err) {
      setDialogError(err instanceof ApiError ? err.detail : `Failed to ${mode} timesheet.`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="bg-white rounded-2xl border border-neutral-200/90 p-6 sm:p-7 flex items-start gap-4">
        <span className="w-1.5 self-stretch rounded-full bg-[#E91D27] shrink-0" />
        <div>
          <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-[0.14em] text-[#E91D27] mb-1">
            <ClipboardCheck className="w-3.5 h-3.5" />
            Decisions
          </div>
          <h1 className="font-display text-2xl font-extrabold text-[#171717]">Approvals</h1>
          <p className="text-sm text-neutral-500 mt-1 max-w-2xl">
            Leave and timesheets waiting for your decision, and timesheets you approved. On a timesheet you see
            hours, notes and where each line came from.
          </p>
        </div>
      </div>

      <LeaveApprovals />

      <h2 className="font-display text-base font-bold text-[#171717]">Timesheets</h2>
      <div className="inline-flex rounded-full bg-neutral-100 p-1" role="group" aria-label="Show timesheets">
        {(["pending", "approved"] as const).map((v) => (
          <button
            key={v}
            type="button"
            aria-pressed={view === v}
            onClick={() => switchView(v)}
            className={`px-4 py-1.5 rounded-full text-xs font-semibold transition cursor-pointer ${
              view === v ? "bg-[#171717] text-white" : "text-neutral-600 hover:text-[#171717]"
            }`}
          >
            {v === "pending" ? "Pending" : "Approved"}
          </button>
        ))}
      </div>

      {error && (
        <div role="alert" className="rounded-xl bg-red-50 border border-red-200 px-4 py-3 text-sm text-[#E91D27] flex items-center justify-between gap-3">
          <span>{error}</span>
          <button type="button" aria-label="Dismiss" onClick={() => setError(null)} className="cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}
      {notice && (
        <div className="rounded-xl bg-emerald-50 border border-emerald-200 px-4 py-3 text-sm text-emerald-800 flex items-center justify-between gap-3">
          <span>{notice}</span>
          <button type="button" aria-label="Dismiss" onClick={() => setNotice(null)} className="cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      <div className="bg-white rounded-2xl border border-neutral-200/90 overflow-x-auto">
        <table className="w-full text-xs">
          <thead className="bg-[#F7F7F8] text-left text-[11px] uppercase tracking-wider text-neutral-500">
            <tr>
              <th className="px-4 py-3 font-semibold">Employee</th>
              <th className="px-4 py-3 font-semibold">Week of</th>
              <th className="px-4 py-3 font-semibold">Stage</th>
              <th className="px-4 py-3 font-semibold">Project / group</th>
              <th className="px-4 py-3 font-semibold text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {loading && approvals.length === 0 ? (
              <tr>
                <td colSpan={5} className="px-4 py-6 text-center text-neutral-500">
                  Loading...
                </td>
              </tr>
            ) : approvals.length === 0 ? (
              <tr>
                <td colSpan={5} className="px-4 py-6 text-center text-neutral-500">
                  {view === "pending" ? "No timesheets waiting for you." : "No approved timesheets."}
                </td>
              </tr>
            ) : (
              approvals.map((a) => {
                const open = expanded === a.id;
                const total = a.groups.reduce((s, g) => s + g.lines.reduce((t, ln) => t + ln.hours, 0), 0);
                const overtime = a.groups.reduce((s, g) => s + g.overtime_hours, 0);
                return (
                  <Fragment key={a.id}>
                    <tr>
                      <td className="px-4 py-3 font-semibold text-[#171717]">{a.employee_name}</td>
                      <td className="px-4 py-3">{dateLabel(a.week_start)}</td>
                      <td className="px-4 py-3">{STAGE_LABELS[a.stage]}</td>
                      <td className="px-4 py-3 text-neutral-600">
                        {projectNames(a)}
                        <span className="text-neutral-400"> &bull; {overtime > 0 ? hoursApart(total - overtime, overtime) : `${total}h`}</span>
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex justify-end gap-2">
                          <button
                            type="button"
                            aria-expanded={open}
                            aria-controls={`approval-${a.id}`}
                            onClick={() => setExpanded(open ? null : a.id)}
                            className={smallButton}
                          >
                            {open ? "Hide hours" : "Show hours"}
                          </button>
                          {view === "pending" ? (
                            <>
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => void approve(a)}
                                className="rounded-full bg-emerald-600 hover:bg-emerald-700 text-white font-semibold px-3 py-1 cursor-pointer disabled:opacity-50"
                              >
                                Approve
                              </button>
                              <button
                                type="button"
                                disabled={busy}
                                onClick={() => openDialog(a, "return")}
                                className="rounded-full border border-neutral-200 hover:border-red-300 hover:text-[#E91D27] text-neutral-600 font-semibold px-3 py-1 cursor-pointer disabled:opacity-50"
                              >
                                Return
                              </button>
                            </>
                          ) : (
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => openDialog(a, "reopen")}
                              className="rounded-full border border-neutral-200 hover:border-red-300 hover:text-[#E91D27] text-neutral-600 font-semibold px-3 py-1 cursor-pointer disabled:opacity-50"
                            >
                              Reopen
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                    {open && (
                      <tr id={`approval-${a.id}`}>
                        <td colSpan={5} className="px-4 pb-4 bg-[#F7F7F8]">
                          <HoursGrid approval={a} />
                          {a.allocations?.some((p) => p.allocated_hours !== null) && (
                            <section
                              aria-label="Planned and actual hours"
                              className="mt-3 bg-white rounded-xl border border-neutral-200 overflow-x-auto"
                            >
                              <PlannedHoursTable projects={a.allocations} withOvertime={overtime > 0} />
                            </section>
                          )}
                          {view === "pending" && <PresencePanel userId={a.user_id} weekStart={a.week_start} />}
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {dialog && (
        <div className="fixed inset-0 z-50 bg-black/40 backdrop-blur-xs flex items-center justify-center p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="reason-dialog-title"
            onKeyDown={(e) => e.key === "Escape" && setDialog(null)}
            className="bg-white rounded-2xl border border-neutral-200 max-w-md w-full p-6 shadow-xl"
          >
            <div className="flex items-center justify-between mb-3">
              <h2 id="reason-dialog-title" className="font-display text-lg font-bold text-[#171717]">
                {dialog.mode === "return" ? "Return timesheet" : "Reopen approved timesheet"}
              </h2>
              <button
                type="button"
                aria-label="Close"
                onClick={() => setDialog(null)}
                className="p-1.5 rounded-full hover:bg-neutral-100 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="rounded-xl bg-[#F7F7F8] border border-neutral-200 p-3.5 text-xs space-y-1 mb-4">
              <div className="font-bold text-[#171717]">{dialog.approval.employee_name}</div>
              <div className="text-neutral-600">
                Week of {dateLabel(dialog.approval.week_start)} &bull; {STAGE_LABELS[dialog.approval.stage]} &bull;{" "}
                {projectNames(dialog.approval)}
              </div>
            </div>

            {dialogError && (
              <div role="alert" className="rounded-xl bg-red-50 border border-red-200 p-3 text-xs text-[#E91D27] mb-4">
                {dialogError}
              </div>
            )}

            <form onSubmit={submitDialog} className="space-y-4">
              <label className="block text-xs font-semibold text-neutral-700">
                Reason (required)
                <textarea
                  rows={3}
                  autoFocus
                  required
                  maxLength={400}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  className={`${inputClass} mt-1 font-normal`}
                />
                <span className="block font-normal text-neutral-500 mt-1">
                  {dialog.mode === "return"
                    ? "The employee sees this reason and must resubmit."
                    : "The approved week goes back to the employee to correct and resubmit. They see this reason."}
                </span>
              </label>

              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setDialog(null)}
                  className="rounded-full border border-neutral-200 px-4 py-2 text-xs font-semibold text-neutral-600 hover:bg-neutral-50 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="rounded-full text-white text-xs font-semibold px-5 py-2 transition cursor-pointer disabled:opacity-50 bg-[#E91D27] hover:bg-red-700"
                >
                  {busy ? "Saving..." : dialog.mode === "return" ? "Return" : "Reopen"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};

// Read-only week grid: one row per line, hours under its day. Mirrors My timesheet without editing.
const HoursGrid: React.FC<{ approval: Approval }> = ({ approval }) => {
  const days = weekDays(approval.week_start);
  const lines = approval.groups.flatMap((g) => g.lines);
  const totals = [{ label: "Day total", lines: lines.filter((ln) => !ln.overtime) }];
  if (lines.some((ln) => ln.overtime)) {
    totals[0].label = "Normal hours";
    totals.push({ label: "Overtime", lines: lines.filter((ln) => ln.overtime) });
  }
  return (
    <table className="w-full text-xs mt-3 bg-white rounded-xl border border-neutral-200">
      <caption className="sr-only">
        Hours for {approval.employee_name}, week of {dateLabel(approval.week_start)}
      </caption>
      <thead>
        <tr className="text-neutral-500">
          <th scope="col" className="text-left font-semibold px-4 py-2 min-w-56">Line</th>
          {days.map((d) => (
            <th key={d} scope="col" className="font-semibold px-2 py-2 text-center min-w-14">
              {dayLabel(d)}
            </th>
          ))}
        </tr>
      </thead>
      {approval.groups.length === 0 && (
        <tbody className="border-t border-neutral-200">
          <tr>
            <td colSpan={days.length + 1} className="px-4 py-2 text-neutral-500">No hours logged.</td>
          </tr>
        </tbody>
      )}
      {approval.groups.map((g) => (
        <tbody key={g.project_id ?? "internal"} className="border-t border-neutral-200">
          <tr className="bg-neutral-50">
            <th scope="rowgroup" colSpan={days.length + 1} className="text-left px-4 py-2 font-bold text-[#171717]">
              {g.name}
              {g.overtime_hours > 0 && (
                <span className="font-normal text-neutral-600"> &bull; {hoursApart(g.normal_hours, g.overtime_hours)}</span>
              )}
            </th>
          </tr>
          {g.lines.map((ln, i) => (
            <tr key={i} className="border-t border-neutral-100">
              <td className="px-4 py-2 align-top">
                <div className="font-semibold text-[#171717]">{ln.type}</div>
                <div className="flex flex-wrap gap-1 mt-1">
                  <span className="text-[10px] px-1.5 py-0.5 rounded bg-neutral-100 text-neutral-600">
                    {ln.source_label}
                  </span>
                  {ln.flags.map((f) => (
                    <span key={f} className="text-[10px] px-1.5 py-0.5 rounded bg-amber-50 text-amber-800 border border-amber-200">
                      {FLAG_LABELS[f] ?? f}
                    </span>
                  ))}
                </div>
                {ln.note && (
                  <div className="text-neutral-500 mt-1">
                    {ln.overtime && "Reason: "}
                    {ln.note}
                  </div>
                )}
              </td>
              {days.map((d) => (
                <td key={d} className="px-2 py-2 text-center tabular-nums align-top font-semibold text-[#171717]">
                  {d === ln.day ? ln.hours : null}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      ))}
      <TimeOffRows timeOff={approval.time_off} days={days} />
      <tfoot className="border-t-2 border-neutral-200">
        {totals.map((t) => (
          <tr key={t.label}>
            <th scope="row" className="text-left px-4 py-2 font-bold text-[#171717]">{t.label}</th>
            {days.map((d) => (
              <td key={d} className="px-2 py-2 text-center tabular-nums font-bold text-[#171717]">
                {t.lines.filter((ln) => ln.day === d).reduce((s, ln) => s + ln.hours, 0) || "–"}
              </td>
            ))}
          </tr>
        ))}
      </tfoot>
    </table>
  );
};

// Mounted only when a row is expanded, so it loads lazily. Yes/no per day per project: no event detail.
const PresencePanel: React.FC<{ userId: string; weekStart: string }> = ({ userId, weekStart }) => {
  const [data, setData] = useState<EvidencePresence | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    const qs = new URLSearchParams({ user_id: userId, week_start: weekStart });
    apiRequest<EvidencePresence>(`/api/integrations/evidence-presence?${qs}`)
      .then((d) => live && setData(d))
      .catch((err) => {
        if (live) setMessage(err instanceof ApiError && err.status === 403 ? "Not available." : "Unable to load team activity.");
      });
    return () => {
      live = false;
    };
  }, [userId, weekStart]);

  const days = weekDays(weekStart);
  return (
    <section className="mt-3 bg-white rounded-xl border border-neutral-200 p-3 text-xs" aria-label="Team activity this week">
      <h3 className="font-bold text-[#171717] mb-2">Team activity this week</h3>
      {message ? (
        <p className="text-neutral-500">{message}</p>
      ) : !data ? (
        <p className="text-neutral-500">Loading...</p>
      ) : data.projects.length === 0 ? (
        <p className="text-neutral-500">No projects to show.</p>
      ) : (
        <table className="w-full">
          <thead>
            <tr className="text-neutral-500">
              <th scope="col" className="text-left font-semibold py-1 min-w-24">Project</th>
              {days.map((d) => (
                <th key={d} scope="col" className="font-semibold px-2 py-1 text-center">
                  {dayLabel(d)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.projects.map((p) => (
              <tr key={p.project_id} className="border-t border-neutral-100">
                <th scope="row" className="text-left font-semibold py-1 text-[#171717]">{p.project_code}</th>
                {days.map((d) => {
                  const yes = p.days.find((x) => x.day === d)?.has_evidence;
                  return (
                    <td key={d} className={`px-2 py-1 text-center ${yes ? "text-emerald-700 font-semibold" : "text-neutral-400"}`}>
                      {yes ? "yes" : "no"}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
};
