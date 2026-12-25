import React, { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { dateLabel, thisAndNextYear } from "../../shared/dates";
import { countsFor, FULL_TIME_WEEK, inDays } from "../../shared/leave";
import type { LeavePolicy, LeaveType } from "../../shared/types";
import { buttonClass, inputClass, labelClass, SettingsCard, smallButton } from "./SettingsCard";
import { useCardAction } from "./useCardAction";

export const LeaveAllowancesCard: React.FC<{ types: LeaveType[] }> = ({ types }) => {
  const [thisYear, nextYear] = thisAndNextYear();
  const { busy, error, notice, setError, run } = useCardAction();
  const [policies, setPolicies] = useState<LeavePolicy[] | null>(null);
  const [form, setForm] = useState({ type_id: "", hours: "", from: `${nextYear}-01-01` });
  const hoursInput = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      setPolicies(await apiRequest<LeavePolicy[]>("/api/leave/policies"));
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to load the yearly allowances.");
    }
  }, [setError]);

  useEffect(() => {
    void load();
  }, [load]);

  const typeId = form.type_id || types[0]?.id || "";
  const typeName = (id: string) => types.find((t) => t.id === id)?.name ?? "";
  // The server corrects the policy with the same start date, from this year on.
  const canCorrect = (p: LeavePolicy) => Number(p.effective_from.slice(0, 4)) >= thisYear;
  const corrects = policies?.find((p) => p.type_id === typeId && p.effective_from === form.from && canCorrect(p));

  const rows = types.flatMap((t) => {
    const own = (policies ?? []).filter((p) => p.type_id === t.id);
    return own
      .map((p) => ({ policy: p, counts: countsFor(own, p, thisYear) }))
      .filter((r) => r.counts !== null || canCorrect(r.policy)); // the rest only decided past years
  });

  const save = (e: React.FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const saved = await apiRequest<LeavePolicy>("/api/leave/policies", {
        method: "POST",
        body: JSON.stringify({ type_id: typeId, hours_per_year: Number(form.hours), effective_from: form.from }),
      });
      setForm({ type_id: typeId, hours: "", from: `${nextYear}-01-01` });
      await load();
      return `${typeName(saved.type_id)}: ${saved.hours_per_year}h a year from ${dateLabel(saved.effective_from)} saved.`;
    }, "Failed to save the yearly allowance.");
  };

  return (
    <SettingsCard
      id="leave-allowances"
      title="Yearly allowances"
      help="Hours are for a 40h week; each person gets a share in proportion to their weekly hours. A year uses the allowance in force on 1 January, so a change during a year counts from the next year. Only a type's first allowance counts in the year it starts."
      error={error}
      notice={notice}
    >
      {policies === null ? (
        !error && <p className="text-xs text-neutral-500">Loading...</p>
      ) : rows.length === 0 ? (
        <p className="text-xs text-neutral-500">No yearly allowances yet.</p>
      ) : (
        <ul className="divide-y divide-neutral-100 border-y border-neutral-100">
          {rows.map(({ policy: p, counts }) => (
            <li key={p.id} className="py-3 flex flex-wrap items-center justify-between gap-3 text-xs">
              <div>
                <span className="font-semibold text-[#171717]">{typeName(p.type_id)}</span>
                <span className="tabular-nums">
                  {" "}· {p.hours_per_year}h a year ({inDays(p.hours_per_year, FULL_TIME_WEEK)})
                </span>
                <div className="text-neutral-500 mt-0.5">
                  Starts {dateLabel(p.effective_from)} ·{" "}
                  {counts ? `counts for ${counts}` : "not used, because a later one replaces it"} · set by{" "}
                  {p.created_by_name ?? "the system"}
                </div>
              </div>
              {canCorrect(p) && (
                <button
                  type="button"
                  disabled={busy}
                  aria-label={`Correct ${typeName(p.type_id)} from ${dateLabel(p.effective_from)}`}
                  onClick={() => {
                    setForm({ type_id: p.type_id, hours: String(p.hours_per_year), from: p.effective_from });
                    hoursInput.current?.focus();
                  }}
                  className={smallButton}
                >
                  Correct
                </button>
              )}
            </li>
          ))}
        </ul>
      )}

      {types.length > 0 && (
        <form onSubmit={save} className="space-y-3">
          <h3 className="text-xs font-bold text-[#171717]">Add or correct an allowance</h3>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 items-end">
            <label className={labelClass}>
              Leave type
              <select value={typeId} onChange={(e) => setForm({ ...form, type_id: e.target.value })} className={inputClass}>
                {types.map((t) => (
                  <option key={t.id} value={t.id}>{t.name}</option>
                ))}
              </select>
            </label>
            <label className={labelClass}>
              Hours a year (40h week)
              <input
                ref={hoursInput}
                type="number"
                required
                min={0}
                max={2000}
                step={0.25}
                value={form.hours}
                onChange={(e) => setForm({ ...form, hours: e.target.value })}
                className={inputClass}
              />
            </label>
            <label className={labelClass}>
              Starts on
              <input
                type="date"
                required
                value={form.from}
                onChange={(e) => setForm({ ...form, from: e.target.value })}
                className={inputClass}
              />
            </label>
          </div>
          {corrects && (
            <p className="text-xs text-amber-800">
              {typeName(typeId)} already has {corrects.hours_per_year}h from this date. Saving corrects it and changes the
              balances of the years it counts for.
            </p>
          )}
          <button type="submit" disabled={busy} className={buttonClass}>
            {corrects ? "Save correction" : "Add allowance"}
          </button>
        </form>
      )}
    </SettingsCard>
  );
};
