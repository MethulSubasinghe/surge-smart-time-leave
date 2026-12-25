import React, { useCallback, useEffect, useState } from "react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { dateRange, withReadableDates } from "../../shared/dates";
import { leavePeriod, paidSplit } from "../../shared/leave";
import type { BalanceChange, LeaveApproval, LeaveDecision } from "../../shared/types";
import { LeaveFiguresView } from "../leave/LeaveFiguresView";
import { SettingsCard } from "../settings/SettingsCard";
import { ReasonDialog } from "./ReasonDialog";

type Mode = "keep_paid" | "reject" | "signoff_yes" | "signoff_no" | "refuse_cancellation";

const DIALOGS: Record<Mode, { title: string; label: string; help: string; submitLabel: string }> = {
  keep_paid: {
    title: "Keep the extra hours paid",
    label: "Why should they stay paid? (required, at least 3 characters)",
    help: "HR or Leadership reads this and decides. The leave is approved after their answer.",
    submitLabel: "Approve and ask",
  },
  reject: {
    title: "Reject leave",
    label: "Reason (required, at least 3 characters)",
    help: "The employee sees this reason.",
    submitLabel: "Reject",
  },
  signoff_yes: {
    title: "Pay the extra hours",
    label: "Reason (required, at least 3 characters)",
    help: "The leave is approved and all of it is paid. The employee sees this reason.",
    submitLabel: "Pay them",
  },
  signoff_no: {
    title: "Leave the extra hours unpaid",
    label: "Reason (required, at least 3 characters)",
    help: "The leave is still approved, with these hours unpaid. The employee sees this reason.",
    submitLabel: "Leave unpaid",
  },
  refuse_cancellation: {
    title: "Refuse the cancellation",
    label: "Reason (required, at least 3 characters)",
    help: "The leave stays approved. The employee sees this reason.",
    submitLabel: "Refuse",
  },
};

const approveButton =
  "rounded-full bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold px-3 py-1.5 cursor-pointer disabled:opacity-50";
const otherButton =
  "rounded-full border border-neutral-200 hover:border-[#171717] text-neutral-700 text-xs font-semibold px-3 py-1.5 cursor-pointer disabled:opacity-50";

// Tells screen readers which request a button belongs to.
const about = (a: LeaveApproval) => ({ "aria-describedby": `leave-who-${a.id} leave-when-${a.id}` });

// Not paid_hours: hours above the balance that were kept paid never came off it.
const givenBack = (a: LeaveApproval) => {
  const hours = a.balances.reduce((sum, b) => sum + b.after_hours - b.before_hours, 0);
  return hours > 0 ? `If you agree, ${hours}h go back to the balance.` : "If you agree, no yearly balance changes.";
};

// The refusal that carries new figures: more hours would be unpaid than this page showed.
const whatChanged = (a: LeaveApproval, body: unknown): string | null => {
  const now = body as { unpaid_hours?: number; balances?: BalanceChange[] } | null;
  if (typeof now?.unpaid_hours !== "number") return null;
  const balances = (now.balances ?? []).flatMap((b) => {
    const old = a.balances.find((o) => o.year === b.year);
    return old && old.before_hours !== b.before_hours
      ? [` The ${b.year} balance went from ${old.before_hours}h to ${b.before_hours}h.`]
      : [];
  });
  return (
    `Nothing was decided, because the figures changed after you opened this page. Unpaid hours went from ` +
    `${a.unpaid_hours}h to ${now.unpaid_hours}h.${balances.join("")} Check the new figures and decide again.`
  );
};

export const LeaveApprovals: React.FC = () => {
  const [items, setItems] = useState<LeaveApproval[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // Shown on the request it is about, or above the list when that request is gone.
  const [problem, setProblem] = useState<{ item: LeaveApproval; text: string } | null>(null);
  const [dialog, setDialog] = useState<{ item: LeaveApproval; mode: Mode } | null>(null);
  const [dialogError, setDialogError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const list = await apiRequest<LeaveApproval[]>("/api/leave/approvals");
      setItems(list);
      setLoadError(null);
      return list;
    } catch (err) {
      setLoadError(err instanceof ApiError ? err.detail : "Unable to load the leave requests.");
      return null;
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const decide = async (
    item: LeaveApproval, action: "approve" | "reject" | "signoff" | "cancellation", body: object, done: string
  ) => {
    setBusy(true);
    setNotice(null);
    setProblem(null);
    setDialogError(null);
    try {
      await apiRequest<LeaveDecision>(`/api/leave/requests/${item.id}/${action}`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      setNotice(done);
      setDialog(null);
      await load(); // buttons stay disabled until the list shows the new state
    } catch (err) {
      const refused = err instanceof ApiError && err.status < 500;
      const list = await load();
      const isGone = list !== null && !list.some((i) => i.id === item.id);
      if (dialog && !refused && !isGone) {
        setDialogError("We could not confirm your decision. Try again."); // the typed reason stays
      } else {
        setDialog(null);
        setProblem({
          item,
          text: refused
            ? whatChanged(item, err.body) ?? withReadableDates(err.detail)
            : isGone
            ? "We could not confirm your decision, but this request is no longer waiting, so it most likely arrived."
            : "We could not confirm your decision. Try again.",
        });
      }
    }
    setBusy(false);
  };

  const submitReason = (reason: string) => {
    if (!dialog) return;
    const { item, mode } = dialog;
    // The figure on this screen: the server refuses when it became worse.
    const { unpaid_hours, user_name } = item;
    if (mode === "reject") void decide(item, "reject", { reason }, `Rejected ${user_name}'s leave.`);
    else if (mode === "refuse_cancellation")
      void decide(item, "cancellation", { approve: false, reason }, `Refused. ${user_name}'s leave stays approved.`);
    else if (mode === "keep_paid")
      void decide(
        item, "approve", { unpaid_hours, keep_paid: true, paid_reason: reason },
        `${user_name}'s leave now waits for HR or Leadership to decide about the ${unpaid_hours}h.`
      );
    else {
      const approve = mode === "signoff_yes";
      void decide(
        item, "signoff", { approve, reason, unpaid_hours },
        `${user_name}'s leave is approved, with the extra hours ${approve ? "paid" : "unpaid"}.`
      );
    }
  };

  const openDialog = (item: LeaveApproval, mode: Mode) => {
    setDialogError(null);
    setDialog({ item, mode });
  };

  const gone = problem && !items?.some((i) => i.id === problem.item.id);

  return (
    <SettingsCard
      id="leave-approvals"
      title={`Leave requests${items ? ` (${items.length})` : ""}`}
      help="Leave and cancellations waiting for your decision. Hours above the balance are unpaid unless you ask to keep them paid and HR or Leadership agrees."
      error={gone ? `${problem.item.user_name}: ${problem.text}` : loadError}
      notice={notice}
      focusNotice
      wide
    >
      {items === null ? (
        !loadError && <p className="text-xs text-neutral-500">Loading...</p>
      ) : items.length === 0 ? (
        <p className="text-xs text-neutral-500">No leave requests waiting for you.</p>
      ) : (
        <ul className="space-y-4">
          {items.map((a) => (
            <li key={a.id} aria-label={`${a.user_name}, ${leavePeriod(a)}`} className="rounded-xl border border-neutral-200 p-4 space-y-3 text-xs text-neutral-700 break-words">
              <div>
                <h3 id={`leave-who-${a.id}`} className="text-sm font-bold text-[#171717]">
                  {a.user_name}: {a.type_name}
                </h3>
                <p id={`leave-when-${a.id}`}>{leavePeriod(a)}</p>
                {a.stage === "cancellation" && (
                  <p className="mt-1 font-semibold text-amber-800">
                    Asks to cancel this approved leave. It stays valid until you agree.
                  </p>
                )}
              </div>
              <LeaveFiguresView figures={a} />
              {a.weeks.length > 0 && (
                <details>
                  <summary className="cursor-pointer font-semibold text-neutral-600">Hours left for work per week</summary>
                  <ul className="mt-1 space-y-0.5 tabular-nums">
                    {a.weeks.map((w) => (
                      <li key={w.week_start}>
                        Week of {dateRange(w.week_start, w.week_start)}: {w.available_hours}h left,{" "}
                        {w.planned_hours === null ? "none planned" : `${w.planned_hours}h planned`} on projects
                      </li>
                    ))}
                  </ul>
                </details>
              )}
              {a.reason && <p>Private reason{a.stage === "cancellation" && " for the leave"}, for you only: {a.reason}</p>}
              {a.stage === "cancellation" && (
                <>
                  <p>
                    {a.cancellation_reason
                      ? `Private reason for cancelling, for you only: ${a.cancellation_reason}`
                      : "No reason was given for cancelling."}
                  </p>
                  <p className="tabular-nums">{givenBack(a)}</p>
                </>
              )}
              {a.stage === "signoff" && (
                <p>
                  The approver asks to keep {a.unpaid_hours}h above the limit paid: {a.paid_reason}
                </p>
              )}
              {problem?.item.id === a.id && (
                <div role="alert" className="rounded-xl bg-red-50 border border-red-200 p-3 text-[#E91D27]">{problem.text}</div>
              )}
              <div className="flex flex-wrap gap-2">
                {a.stage === "approval" && (
                  <>
                    <button
                      type="button"
                      {...about(a)}
                      disabled={busy}
                      onClick={() =>
                        void decide(a, "approve", { unpaid_hours: a.unpaid_hours }, `Approved ${a.user_name}'s leave, ${leavePeriod(a)}.`)
                      }
                      className={approveButton}
                    >
                      Approve
                    </button>
                    {a.can_keep_paid && (
                      <button type="button" {...about(a)} disabled={busy} onClick={() => openDialog(a, "keep_paid")} className={otherButton}>
                        Approve and ask to keep the extra hours paid
                      </button>
                    )}
                    <button type="button" {...about(a)} disabled={busy} onClick={() => openDialog(a, "reject")} className={otherButton}>
                      Reject
                    </button>
                  </>
                )}
                {a.stage === "signoff" && (
                  <>
                    <button type="button" {...about(a)} disabled={busy} onClick={() => openDialog(a, "signoff_yes")} className={approveButton}>
                      Yes, pay the extra hours
                    </button>
                    <button type="button" {...about(a)} disabled={busy} onClick={() => openDialog(a, "signoff_no")} className={otherButton}>
                      No, leave them unpaid
                    </button>
                  </>
                )}
                {a.stage === "cancellation" && (
                  <>
                    <button
                      type="button"
                      {...about(a)}
                      disabled={busy}
                      onClick={() =>
                        void decide(a, "cancellation", { approve: true }, `Cancelled ${a.user_name}'s leave, ${leavePeriod(a)}.`)
                      }
                      className={approveButton}
                    >
                      Agree to cancel
                    </button>
                    <button type="button" {...about(a)} disabled={busy} onClick={() => openDialog(a, "refuse_cancellation")} className={otherButton}>
                      Refuse
                    </button>
                  </>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {dialog && (
        <ReasonDialog
          {...DIALOGS[dialog.mode]}
          about={`${dialog.item.user_name}, ${leavePeriod(dialog.item)}: ${dialog.item.total_hours}h, ${paidSplit(dialog.item)}.`}
          busy={busy}
          error={dialogError}
          onSubmit={submitReason}
          onClose={() => setDialog(null)}
        />
      )}
    </SettingsCard>
  );
};
