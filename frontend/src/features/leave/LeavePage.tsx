import React, { useCallback, useEffect, useState } from "react";
import { CalendarDays } from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { YearPicker } from "../../shared/components/YearPicker";
import { fullDateLabel, thisAndNextYear } from "../../shared/dates";
import { dayHours, FULL_TIME_WEEK, inDays } from "../../shared/leave";
import type { Holiday, LeaveBalance, LeaveBalances, LeaveType } from "../../shared/types";
import { useAuth } from "../auth/AuthContext";
import { HrLeaveCorrections } from "./HrLeaveCorrections";
import { HrLeaveRequests } from "./HrLeaveRequests";
import { LeaveRequestForm } from "./LeaveRequestForm";
import { MyLeaveRequests } from "./MyLeaveRequests";

const hasHours = (b: LeaveBalance) =>
  [b.entitlement_hours, b.adjustment_hours, b.used_hours, b.pending_hours].some((h) => h !== 0);

export const LeavePage: React.FC = () => {
  const { user } = useAuth();
  const [year, setYear] = useState(() => thisAndNextYear()[0]);
  const [data, setData] = useState<{ balances: LeaveBalances; types: LeaveType[]; holidays: Holiday[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Goes up when a request was sent or withdrawn: everything on the page then loads again.
  const [version, setVersion] = useState(0);
  const reload = useCallback(() => setVersion((v) => v + 1), []);

  // isLive drops a response that lands after the user moved to the other year.
  const loadData = useCallback(async (isLive: () => boolean) => {
    setError(null);
    try {
      const [balances, types, holidays] = await Promise.all([
        apiRequest<LeaveBalances>(`/api/leave/balances/me?year=${year}`),
        apiRequest<LeaveType[]>("/api/leave/types"),
        apiRequest<Holiday[]>(`/api/leave/holidays?year=${year}`),
      ]);
      if (isLive()) setData({ balances, types, holidays });
    } catch (err) {
      if (isLive()) setError(err instanceof ApiError ? err.detail : "Unable to load your leave.");
    }
  }, [year, version]);

  useEffect(() => {
    let live = true;
    void loadData(() => live);
    return () => {
      live = false;
    };
  }, [loadData]);

  if (!user) return null;
  const weekly = user.weekly_capacity_hours;
  // The old data stays while another year loads, so a half-filled request form is not lost.
  const shown = data?.balances.year === year;
  const eligible = data?.balances.paid_leave_eligible ?? true;
  // A type that is switched off, or someone without paid leave, is shown only when there are hours to explain.
  const balances = (data?.balances.balances ?? []).filter((b) => (eligible && b.is_active) || hasHours(b));
  const requestable = (data?.types ?? []).filter((t) => t.is_active && (eligible || !t.is_paid));
  const others = requestable.filter((t) => !t.balance_limited);

  return (
    <div className="space-y-6">
      <div className="bg-white rounded-2xl border border-neutral-200/90 p-6 sm:p-7 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div className="flex items-start gap-4">
          <span className="w-1.5 self-stretch rounded-full bg-[#E91D27] shrink-0" />
          <div>
            <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-[0.14em] text-[#E91D27] mb-1">
              <CalendarDays className="w-3.5 h-3.5" />
              Time off
            </div>
            <h1 className="font-display text-2xl font-extrabold text-[#171717]">Leave</h1>
            <p className="text-sm text-neutral-500 mt-1 max-w-2xl">
              Ask for leave, follow your requests, and see your balances and the public holidays. One day of
              leave is {dayHours(weekly)}h for you.
            </p>
          </div>
        </div>
        <fieldset className="min-w-0 lg:shrink-0">
          <legend className="sr-only">Year</legend>
          <YearPicker year={year} onChange={setYear} />
        </fieldset>
      </div>

      {error && (
        <div role="alert" className="rounded-xl bg-red-50 border border-red-200 px-4 py-3 text-sm text-[#E91D27]">{error}</div>
      )}

      {!shown ? (
        !error && (
          <div className="bg-white rounded-2xl border border-neutral-200/90 p-10 text-center text-sm text-neutral-500">
            Loading your leave...
          </div>
        )
      ) : (
        <section aria-labelledby="balances-title" className="bg-white rounded-2xl border border-neutral-200/90 p-6 space-y-4">
          <h2 id="balances-title" className="font-display text-base font-bold text-[#171717]">Balances for {year}</h2>
          {!eligible && (
            <p className="text-sm text-neutral-700">
              Your contract does not include paid leave, so you have no yearly leave balance. If you think this is
              wrong, ask HR.
            </p>
          )}
          {eligible && balances.length === 0 && (
            <p className="text-sm text-neutral-500">No leave type has a yearly balance.</p>
          )}
          {balances.length > 0 && (
            <>
              <p className="text-xs text-neutral-500">
                Available is what you can still ask for. Requests waiting for a decision are already taken off.
              </p>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                {balances.map((b) => (
                  <BalanceCard key={b.type_id} balance={b} weekly={weekly} />
                ))}
              </div>
            </>
          )}
          {others.length > 0 && (
            <p className="text-xs text-neutral-500">
              {eligible ? "Without a yearly balance: " : "You can still take: "}
              {others
                .map((t) =>
                  t.request_limit_hours !== null
                    ? // Days, because the limit is stated for a 40h week and everyone gets the same days.
                      `${t.name} (paid, up to ${inDays(t.request_limit_hours, FULL_TIME_WEEK)} per request)`
                    : `${t.name} (${t.is_paid ? "paid, " : ""}no limit)`
                )
                .join(", ")}
              .
            </p>
          )}
        </section>
      )}

      {data && <LeaveRequestForm types={requestable} weekly={weekly} version={version} onChanged={reload} />}
      <MyLeaveRequests weekly={weekly} version={version} onChanged={reload} />
      {user.capabilities.can_edit_users && (
        <>
          <HrLeaveCorrections version={version} onChanged={reload} />
          <HrLeaveRequests myId={user.id} version={version} onChanged={reload} />
        </>
      )}

      {shown && data && (
        <section aria-labelledby="holidays-title" className="bg-white rounded-2xl border border-neutral-200/90 p-6">
          <h2 id="holidays-title" className="font-display text-base font-bold text-[#171717]">Public holidays in {year}</h2>
          <p className="text-xs text-neutral-500 mt-1">Leave on these days costs no hours.</p>
          {data.holidays.length === 0 ? (
            <p className="mt-4 text-sm text-neutral-500">HR has not entered any holidays for {year} yet.</p>
          ) : (
            <ul className="mt-3 divide-y divide-neutral-100">
              {data.holidays.map((h) => (
                <li key={h.id} className="py-2 flex gap-4 text-xs">
                  <span className="w-32 shrink-0 text-neutral-500 tabular-nums">{fullDateLabel(h.day)}</span>
                  <span className="font-semibold text-[#171717]">{h.name}</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </div>
  );
};

const BalanceCard: React.FC<{ balance: LeaveBalance; weekly: number }> = ({ balance: b, weekly }) => (
  <div className="rounded-xl border border-neutral-200 p-4">
    <h3 className="text-sm font-bold text-[#171717]">
      {b.type_name}
      {!b.is_active && <span className="font-normal text-neutral-500"> (no longer offered)</span>}
    </h3>
    <dl className="mt-3 space-y-1.5 text-xs">
      {(
        [
          ["Entitlement", b.entitlement_hours],
          ["Adjustments", b.adjustment_hours],
          ["Used", b.used_hours],
          ["Pending", b.pending_hours],
        ] as const
      ).map(([label, hours]) => (
        <div key={label} className="flex justify-between gap-3 tabular-nums">
          <dt className="text-neutral-500">{label}</dt>
          <dd className="text-[#171717]">
            {hours}h <span className="text-neutral-500">({inDays(hours, weekly)})</span>
          </dd>
        </div>
      ))}
      <div className="flex justify-between items-baseline gap-3 pt-2 border-t border-neutral-200 tabular-nums">
        <dt className="font-bold text-[#171717]">Available</dt>
        <dd className={`text-lg font-bold ${b.available_hours < 0 ? "text-[#E91D27]" : "text-[#171717]"}`}>
          {b.available_hours}h{" "}
          <span className="text-xs font-normal text-neutral-500">({inDays(b.available_hours, weekly)})</span>
        </dd>
      </div>
    </dl>
  </div>
);
