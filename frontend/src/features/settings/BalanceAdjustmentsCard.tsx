import React, { useCallback, useEffect, useState } from "react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { thisAndNextYear, TZ } from "../../shared/dates";
import { dayHours, inDays } from "../../shared/leave";
import type { LeaveAdjustment, LeaveType, User } from "../../shared/types";
import { useAuth } from "../auth/AuthContext";
import { buttonClass, inputClass, labelClass, SettingsCard } from "./SettingsCard";
import { useCardAction } from "./useCardAction";

const signed = (hours: number) => `${hours > 0 ? "+" : ""}${hours}h`;

export const BalanceAdjustmentsCard: React.FC<{ types: LeaveType[] }> = ({ types }) => {
  const { user } = useAuth();
  const years = thisAndNextYear();
  const { busy, error, notice, setError, setNotice, run } = useCardAction();
  const [people, setPeople] = useState<User[]>([]);
  const [personId, setPersonId] = useState("");
  const [history, setHistory] = useState<LeaveAdjustment[] | null>(null);
  const emptyForm = { type_id: types[0]?.id ?? "", year: years[0], hours: "", reason: "" };
  const [form, setForm] = useState(emptyForm);

  useEffect(() => {
    apiRequest<User[]>("/api/users?is_active=true")
      .then(setPeople)
      .catch((err) => setError(err instanceof ApiError ? err.detail : "Unable to load the employees."));
  }, [setError]);

  const load = useCallback(async (isLive: () => boolean = () => true) => {
    if (!personId) return;
    try {
      const list = await apiRequest<LeaveAdjustment[]>(`/api/leave/adjustments?user_id=${personId}`);
      if (isLive()) setHistory(list);
    } catch (err) {
      if (isLive()) setError(err instanceof ApiError ? err.detail : "Unable to load the adjustments.");
    }
  }, [personId, setError]);

  useEffect(() => {
    let live = true;
    void load(() => live);
    return () => {
      live = false;
    };
  }, [load]);

  const person = people.find((p) => p.id === personId);
  const typeName = (id: string) => types.find((t) => t.id === id)?.name ?? "";

  const choose = (id: string) => {
    setPersonId(id);
    setHistory(null);
    setForm(emptyForm); // hours and a reason typed for one person must not reach another
    setError(null);
    setNotice(null);
  };

  const add = (e: React.FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const saved = await apiRequest<LeaveAdjustment>("/api/leave/adjustments", {
        method: "POST",
        body: JSON.stringify({ ...form, type_id: form.type_id || types[0]?.id, user_id: personId, hours: Number(form.hours) }),
      });
      setForm(emptyForm);
      await load();
      return `${saved.user_name}: ${typeName(saved.type_id)} ${saved.year} adjusted by ${signed(saved.hours)}.`;
    }, "Failed to save the adjustment.");
  };

  return (
    <SettingsCard
      id="balance-adjustments"
      title="Balance adjustments"
      help="Add or take away hours for one person, for example days carried over. An adjustment cannot be edited or deleted; add an opposite one to undo it. You cannot adjust your own balance: another HR team member must do it."
      error={error}
      notice={notice}
    >
      <label className={`${labelClass} sm:max-w-sm`}>
        Employee
        <select value={personId} disabled={busy} onChange={(e) => choose(e.target.value)} className={inputClass}>
          <option value="" disabled>Choose an employee</option>
          {people.map((p) => (
            <option key={p.id} value={p.id}>
              {p.full_name}{p.id === user?.id ? " (you)" : ""}
            </option>
          ))}
        </select>
      </label>

      {person && (
        <>
          {history === null ? (
            !error && <p className="text-xs text-neutral-500">Loading...</p>
          ) : history.length === 0 ? (
            <p className="text-xs text-neutral-500">No adjustments for {person.full_name} yet.</p>
          ) : (
            <ul aria-label={`Adjustments for ${person.full_name}`} className="divide-y divide-neutral-100 border-y border-neutral-100">
              {history.map((a) => (
                <li key={a.id} className="py-3 text-xs">
                  <span className="font-semibold text-[#171717] tabular-nums">{signed(a.hours)}</span> · {typeName(a.type_id)}{" "}
                  {a.year}
                  <div className="text-neutral-700 mt-0.5 break-words">{a.reason}</div>
                  <div className="text-neutral-500 mt-0.5">
                    {a.created_by_name}, {new Date(a.created_at).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: TZ })}
                  </div>
                </li>
              ))}
            </ul>
          )}

          {person.id === user?.id ? (
            <p className="rounded-xl bg-amber-50 border border-amber-200 p-3 text-xs text-amber-800">
              This is your own balance. Ask another HR team member to adjust it.
            </p>
          ) : (
            <form onSubmit={add} className="space-y-3">
              <h3 className="text-xs font-bold text-[#171717]">Add an adjustment</h3>
              <p className="text-xs text-neutral-500">
                Enter {person.full_name}&apos;s real hours, not hours for a 40h week. One day is{" "}
                {dayHours(person.weekly_capacity_hours)}h for them. Use a minus sign to take hours away.
              </p>
              {!person.paid_leave_eligible && (
                <p className="text-xs text-amber-800">{person.full_name}&apos;s contract does not include paid leave.</p>
              )}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 items-end">
                <label className={labelClass}>
                  Leave type
                  <select required value={form.type_id} onChange={(e) => setForm({ ...form, type_id: e.target.value })} className={inputClass}>
                    {types.map((t) => (
                      <option key={t.id} value={t.id}>{t.name}</option>
                    ))}
                  </select>
                </label>
                <label className={labelClass}>
                  Year
                  <select value={form.year} onChange={(e) => setForm({ ...form, year: Number(e.target.value) })} className={inputClass}>
                    {years.map((y) => (
                      <option key={y} value={y}>{y}</option>
                    ))}
                  </select>
                </label>
                <label className={labelClass}>
                  Hours (+ or −)
                  <input
                    type="number"
                    required
                    min={-2000}
                    max={2000}
                    step={0.25}
                    value={form.hours}
                    onChange={(e) => setForm({ ...form, hours: e.target.value })}
                    className={inputClass}
                  />
                </label>
              </div>
              {Number(form.hours) !== 0 && (
                <p className="text-xs text-neutral-500">
                  That is {inDays(Number(form.hours), person.weekly_capacity_hours)} for {person.full_name}.
                </p>
              )}
              <label className={labelClass}>
                Reason
                <textarea
                  required
                  rows={2}
                  minLength={3}
                  maxLength={500}
                  value={form.reason}
                  onChange={(e) => setForm({ ...form, reason: e.target.value })}
                  className={inputClass}
                />
              </label>
              <button type="submit" disabled={busy} className={buttonClass}>Add adjustment</button>
            </form>
          )}
        </>
      )}
    </SettingsCard>
  );
};
