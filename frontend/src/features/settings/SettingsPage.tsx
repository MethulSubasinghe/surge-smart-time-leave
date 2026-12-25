import React, { useCallback, useEffect, useState } from "react";
import { Settings } from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import type { LeaveType } from "../../shared/types";
import { BalanceAdjustmentsCard } from "./BalanceAdjustmentsCard";
import { HolidaysCard } from "./HolidaysCard";
import { LeaveAllowancesCard } from "./LeaveAllowancesCard";
import { LeaveTypesCard } from "./LeaveTypesCard";
import { TimesheetRulesCard } from "./TimesheetRulesCard";

export const SettingsPage: React.FC = () => {
  // Shared by three cards, so a new type can be given an allowance at once.
  const [types, setTypes] = useState<LeaveType[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadTypes = useCallback(async () => {
    setError(null);
    try {
      setTypes(await apiRequest<LeaveType[]>("/api/leave/types"));
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to load the leave types.");
    }
  }, []);

  useEffect(() => {
    void loadTypes();
  }, [loadTypes]);

  return (
    <div className="space-y-6">
      <div className="bg-white rounded-2xl border border-neutral-200/90 p-6 sm:p-7 flex items-start gap-4">
        <span className="w-1.5 self-stretch rounded-full bg-[#E91D27] shrink-0" />
        <div>
          <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-[0.14em] text-[#E91D27] mb-1">
            <Settings className="w-3.5 h-3.5" />
            HR
          </div>
          <h1 className="font-display text-2xl font-extrabold text-[#171717]">Settings</h1>
          <p className="text-sm text-neutral-500 mt-1 max-w-2xl">
            Timesheet and leave rules that apply to everyone, and corrections to one person&apos;s leave balance.
          </p>
        </div>
      </div>
      {error && (
        <div role="alert" className="rounded-xl bg-red-50 border border-red-200 px-4 py-3 text-sm text-[#E91D27]">{error}</div>
      )}
      <TimesheetRulesCard />
      {types && (
        <>
          <LeaveTypesCard types={types} onChanged={loadTypes} />
          <LeaveAllowancesCard types={types.filter((t) => t.balance_limited)} />
        </>
      )}
      <HolidaysCard />
      {types && <BalanceAdjustmentsCard types={types.filter((t) => t.balance_limited)} />}
    </div>
  );
};
