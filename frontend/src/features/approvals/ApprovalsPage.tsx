import React, { Fragment, useCallback, useEffect, useState } from "react";
import { ClipboardCheck, X } from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import type { Approval, ApprovalDecision } from "../../shared/types";

const DAY_MS = 86_400_000;
// ISO dates parse as UTC midnight, so plain UTC day arithmetic never shifts a date.
const addDays = (iso: string, n: number) =>
  new Date(Date.parse(iso) + n * DAY_MS).toISOString().slice(0, 10);
const weekDays = (weekStart: string) => Array.from({ length: 7 }, (_, n) => addDays(weekStart, n));
console.assert(weekDays("2026-12-12")[6] === "2026-12-18", "weekDays must span the 7 days from week_start");
const dayLabel = (iso: string) =>
  new Date(iso).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", timeZone: "UTC" });
const dateLabel = (iso: string) =>
  new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

const FLAG_LABELS: Record<string, string> = {
  did_you_attend: "did you attend?",
  weak: "weak",
  overlap: "overlap",
  estimate: "estimate",
};

const STAGE_LABELS: Record<Approval["stage"], string> = {
  project: "Project manager",
  final: "Final",
};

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
  const [returning, setReturning] = useState<Approval | null>(null);
  const [reason, setReason] = useState("");
  const [dialogError, setDialogError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      setApprovals(await apiRequest<Approval[]>("/api/timesheets/approvals"));
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to load approvals.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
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

  const openReturn = (a: Approval) => {
    setReturning(a);
    setReason("");
    setDialogError(null);
  };

  const submitReturn = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!returning) return;
    const trimmed = reason.trim();
    if (!trimmed) {
      setDialogError("A reason is required to return a timesheet.");
      return;
    }
    setBusy(true);
    setDialogError(null);
    try {
      await apiRequest<ApprovalDecision>(`/api/timesheets/approvals/${returning.id}/return`, {
        method: "POST",
        body: JSON.stringify({ reason: trimmed }),
      });
      setNotice(`Returned ${returning.employee_name}'s timesheet for changes.`);
      setReturning(null);
      await loadData();
    } catch (err) {
      setDialogError(err instanceof ApiError ? err.detail : "Failed to return timesheet.");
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
            Timesheets
          </div>
          <h1 className="font-display text-2xl font-extrabold text-[#171717]">Approvals</h1>
          <p className="text-sm text-neutral-500 mt-1 max-w-2xl">
            Timesheets waiting for your decision. You see hours, notes and where each line came from.
          </p>
        </div>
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
                  No timesheets waiting for you.
                </td>
              </tr>
            ) : (
              approvals.map((a) => {
                const open = expanded === a.id;
                const total = a.groups.reduce((s, g) => s + g.lines.reduce((t, ln) => t + ln.hours, 0), 0);
                return (
                  <Fragment key={a.id}>
                    <tr>
                      <td className="px-4 py-3 font-semibold text-[#171717]">{a.employee_name}</td>
                      <td className="px-4 py-3">{dateLabel(a.week_start)}</td>
                      <td className="px-4 py-3">{STAGE_LABELS[a.stage]}</td>
                      <td className="px-4 py-3 text-neutral-600">
                        {a.groups.map((g) => g.name).join(", ") || "-"}
                        <span className="text-neutral-400"> &bull; {total}h</span>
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
                            onClick={() => openReturn(a)}
                            className="rounded-full border border-neutral-200 hover:border-red-300 hover:text-[#E91D27] text-neutral-600 font-semibold px-3 py-1 cursor-pointer disabled:opacity-50"
                          >
                            Return
                          </button>
                        </div>
                      </td>
                    </tr>
                    {open && (
                      <tr id={`approval-${a.id}`}>
                        <td colSpan={5} className="px-4 pb-4 bg-[#F7F7F8]">
                          <HoursGrid approval={a} />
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

      {returning && (
        <div className="fixed inset-0 z-50 bg-black/40 backdrop-blur-xs flex items-center justify-center p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="return-timesheet-title"
            onKeyDown={(e) => e.key === "Escape" && setReturning(null)}
            className="bg-white rounded-2xl border border-neutral-200 max-w-md w-full p-6 shadow-xl"
          >
            <div className="flex items-center justify-between mb-3">
              <h2 id="return-timesheet-title" className="font-display text-lg font-bold text-[#171717]">
                Return timesheet
              </h2>
              <button
                type="button"
                aria-label="Close"
                onClick={() => setReturning(null)}
                className="p-1.5 rounded-full hover:bg-neutral-100 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="rounded-xl bg-[#F7F7F8] border border-neutral-200 p-3.5 text-xs space-y-1 mb-4">
              <div className="font-bold text-[#171717]">{returning.employee_name}</div>
              <div className="text-neutral-600">
                Week of {dateLabel(returning.week_start)} &bull; {STAGE_LABELS[returning.stage]} &bull;{" "}
                {returning.groups.map((g) => g.name).join(", ")}
              </div>
            </div>

            {dialogError && (
              <div role="alert" className="rounded-xl bg-red-50 border border-red-200 p-3 text-xs text-[#E91D27] mb-4">
                {dialogError}
              </div>
            )}

            <form onSubmit={submitReturn} className="space-y-4">
              <label className="block text-xs font-semibold text-neutral-700">
                Reason (required)
                <textarea
                  rows={3}
                  autoFocus
                  required
                  maxLength={1000}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  className={`${inputClass} mt-1 font-normal`}
                />
                <span className="block font-normal text-neutral-500 mt-1">
                  The employee sees this reason and must resubmit.
                </span>
              </label>

              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setReturning(null)}
                  className="rounded-full border border-neutral-200 px-4 py-2 text-xs font-semibold text-neutral-600 hover:bg-neutral-50 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="rounded-full text-white text-xs font-semibold px-5 py-2 transition cursor-pointer disabled:opacity-50 bg-[#E91D27] hover:bg-red-700"
                >
                  {busy ? "Saving..." : "Return"}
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
      {approval.groups.map((g) => (
        <tbody key={g.project_id ?? "internal"} className="border-t border-neutral-200">
          <tr className="bg-neutral-50">
            <th scope="rowgroup" colSpan={days.length + 1} className="text-left px-4 py-2 font-bold text-[#171717]">
              {g.name}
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
                {ln.note && <div className="text-neutral-500 mt-1">{ln.note}</div>}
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
      <tfoot className="border-t-2 border-neutral-200">
        <tr>
          <th scope="row" className="text-left px-4 py-2 font-bold text-[#171717]">Day total</th>
          {days.map((d) => (
            <td key={d} className="px-2 py-2 text-center tabular-nums font-bold text-[#171717]">
              {lines.filter((ln) => ln.day === d).reduce((s, ln) => s + ln.hours, 0) || "–"}
            </td>
          ))}
        </tr>
      </tfoot>
    </table>
  );
};
