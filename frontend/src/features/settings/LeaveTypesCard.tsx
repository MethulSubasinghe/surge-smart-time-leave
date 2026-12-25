import React, { useState } from "react";
import { apiRequest } from "../../shared/api/client";
import { FULL_TIME_WEEK, inDays } from "../../shared/leave";
import type { LeaveType } from "../../shared/types";
import { buttonClass, inputClass, labelClass, SettingsCard, smallButton } from "./SettingsCard";
import { useCardAction } from "./useCardAction";

type Rule = "yearly" | "per_request" | "paid_no_limit" | "unpaid";
const EMPTY_FORM = { name: "", code: "", rule: "yearly" as Rule, limit: "" };

const ruleText = (t: LeaveType) =>
  t.balance_limited
    ? "Paid, yearly balance"
    : t.request_limit_hours !== null
    ? `Paid, up to ${t.request_limit_hours}h (${inDays(t.request_limit_hours, FULL_TIME_WEEK)}) per request`
    : t.is_paid
    ? "Paid, no limit"
    : "Unpaid, no limit";

export const LeaveTypesCard: React.FC<{ types: LeaveType[]; onChanged: () => Promise<void> }> = ({ types, onChanged }) => {
  const { busy, error, notice, run } = useCardAction();
  const [form, setForm] = useState(EMPTY_FORM);
  const [editing, setEditing] = useState<{ id: string; limit: string } | null>(null);
  const [lastEdited, setLastEdited] = useState(""); // focus returns to this row's button when its editor closes

  const patch = (t: LeaveType, body: { is_active?: boolean; request_limit_hours?: number }, done: string) =>
    run(async () => {
      await apiRequest<LeaveType>(`/api/leave/types/${t.id}`, { method: "PATCH", body: JSON.stringify(body) });
      setEditing(null);
      await onChanged();
      return done;
    }, "Failed to change the leave type.");

  const add = (e: React.FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const created = await apiRequest<LeaveType>("/api/leave/types", {
        method: "POST",
        body: JSON.stringify({
          name: form.name,
          code: form.code,
          is_paid: form.rule !== "unpaid",
          balance_limited: form.rule === "yearly",
          request_limit_hours: form.rule === "per_request" ? Number(form.limit) : null,
        }),
      });
      setForm(EMPTY_FORM);
      await onChanged();
      return `${created.name} added.${created.balance_limited ? " Now give it a yearly allowance below; until then it is 0h." : ""}`;
    }, "Failed to add the leave type.");
  };

  return (
    <SettingsCard
      id="leave-types"
      title="Leave types"
      help="A type that is switched off stays in past records but is no longer offered. Limits per request are for a 40h week; a person with fewer weekly hours gets the same number of days."
      error={error}
      notice={notice}
    >
      <ul className="divide-y divide-neutral-100 border-y border-neutral-100">
        {types.map((t) => (
          <li key={t.id} className="py-3 flex flex-wrap items-center justify-between gap-3 text-xs">
            <div>
              <span className="font-semibold text-[#171717]">{t.name}</span>
              {!t.is_active && (
                <span className="ml-2 text-[10px] font-semibold px-1.5 py-0.5 rounded bg-neutral-100 text-neutral-600">Off</span>
              )}
              <div className="text-neutral-500 mt-0.5">{ruleText(t)}</div>
            </div>
            {editing?.id === t.id ? (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void patch(t, { request_limit_hours: Number(editing.limit) }, `Limit for ${t.name} saved.`);
                }}
                className="flex items-center gap-1.5"
              >
                <input
                  type="number"
                  required
                  autoFocus
                  min={0.25}
                  max={2000}
                  step={0.25}
                  aria-label={`Hours per request for ${t.name}, for a 40h week`}
                  value={editing.limit}
                  onChange={(e) => setEditing({ id: t.id, limit: e.target.value })}
                  onKeyDown={(e) => e.key === "Escape" && setEditing(null)}
                  className={`${inputClass} mt-0 w-24`}
                />
                <button type="submit" disabled={busy} className={smallButton}>Save</button>
                <button type="button" onClick={() => setEditing(null)} className={smallButton}>Cancel</button>
              </form>
            ) : (
              <div className="flex gap-1.5">
                {t.request_limit_hours !== null && (
                  <button
                    type="button"
                    autoFocus={lastEdited === t.id}
                    aria-label={`Change the limit for ${t.name}`}
                    onClick={() => {
                      setLastEdited(t.id);
                      setEditing({ id: t.id, limit: String(t.request_limit_hours) });
                    }}
                    className={smallButton}
                  >
                    Change limit
                  </button>
                )}
                <button
                  type="button"
                  disabled={busy}
                  aria-label={`Switch ${t.is_active ? "off" : "on"} ${t.name}`}
                  onClick={() => void patch(t, { is_active: !t.is_active }, `${t.name} switched ${t.is_active ? "off" : "on"}.`)}
                  className={smallButton}
                >
                  Switch {t.is_active ? "off" : "on"}
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>

      <form onSubmit={add} className="space-y-3">
        <h3 className="text-xs font-bold text-[#171717]">Add a type</h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 items-end">
          <label className={labelClass}>
            Name
            <input
              required
              minLength={2}
              maxLength={100}
              placeholder="e.g. Study leave"
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
              className={inputClass}
            />
          </label>
          <label className={labelClass}>
            Short code for records
            <input
              required
              pattern="[a-z][a-z0-9_]{1,31}"
              title="2 to 32 small letters, digits or _, starting with a letter"
              placeholder="e.g. study"
              value={form.code}
              onChange={(e) => setForm({ ...form, code: e.target.value })}
              className={inputClass}
            />
          </label>
          <label className={labelClass}>
            Rule
            <select value={form.rule} onChange={(e) => setForm({ ...form, rule: e.target.value as Rule })} className={inputClass}>
              <option value="yearly">Paid, yearly balance</option>
              <option value="per_request">Paid, limit per request</option>
              <option value="paid_no_limit">Paid, no limit</option>
              <option value="unpaid">Unpaid, no limit</option>
            </select>
          </label>
          {form.rule === "per_request" && (
            <label className={labelClass}>
              Hours per request (40h week)
              <input
                type="number"
                required
                min={0.25}
                max={2000}
                step={0.25}
                value={form.limit}
                onChange={(e) => setForm({ ...form, limit: e.target.value })}
                className={inputClass}
              />
            </label>
          )}
        </div>
        <button type="submit" disabled={busy} className={buttonClass}>Add type</button>
      </form>
    </SettingsCard>
  );
};
