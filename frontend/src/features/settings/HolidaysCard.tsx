import React, { useCallback, useEffect, useState } from "react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { YearPicker } from "../../shared/components/YearPicker";
import { fullDateLabel, thisAndNextYear, todayInColombo } from "../../shared/dates";
import type { Holiday } from "../../shared/types";
import { buttonClass, inputClass, labelClass, SettingsCard, smallButton } from "./SettingsCard";
import { useCardAction } from "./useCardAction";

export const HolidaysCard: React.FC = () => {
  const today = todayInColombo();
  const [thisYear, nextYear] = thisAndNextYear();
  const { busy, error, notice, setError, setNotice, run } = useCardAction();
  const [year, setYear] = useState(thisYear);
  const [holidays, setHolidays] = useState<Holiday[] | null>(null);
  const [form, setForm] = useState({ day: "", name: "" });

  const load = useCallback(async (isLive: () => boolean = () => true) => {
    try {
      const list = await apiRequest<Holiday[]>(`/api/leave/holidays?year=${year}`);
      if (isLive()) setHolidays(list);
    } catch (err) {
      if (isLive()) setError(err instanceof ApiError ? err.detail : "Unable to load the holidays.");
    }
  }, [year, setError]);

  useEffect(() => {
    let live = true;
    setHolidays(null);
    void load(() => live);
    return () => {
      live = false;
    };
  }, [load]);

  const add = (e: React.FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const added = await apiRequest<Holiday>("/api/leave/holidays", { method: "POST", body: JSON.stringify(form) });
      setForm({ day: "", name: "" });
      const addedYear = Number(added.day.slice(0, 4));
      if (addedYear === year) await load();
      else setYear(addedYear); // show the list the new holiday is in
      return `${added.name}, ${fullDateLabel(added.day)}, added.`;
    }, "Failed to add the holiday.");
  };

  const remove = (h: Holiday) => {
    if (!window.confirm(`Remove ${h.name}, ${fullDateLabel(h.day)}? It will no longer count as a holiday for anyone.`)) return;
    void run(async () => {
      await apiRequest<Holiday>(`/api/leave/holidays/${h.id}`, { method: "DELETE" });
      await load();
      return `${h.name} removed.`;
    }, "Failed to remove the holiday.");
  };

  return (
    <SettingsCard
      id="holidays"
      title="Public holidays"
      help="Leave on a public holiday costs no hours. Poya days and other holidays that move each year are not filled in for you: enter them from the official government list. Past holidays cannot be added or removed."
      error={error}
      notice={notice}
    >
      <fieldset disabled={busy} className="min-w-0">
        <legend className="sr-only">Holiday year</legend>
        <YearPicker
          year={year}
          onChange={(y) => {
            setYear(y);
            setError(null);
            setNotice(null);
          }}
        />
      </fieldset>
      {holidays === null ? (
        !error && <p className="text-xs text-neutral-500">Loading...</p>
      ) : holidays.length === 0 ? (
        <p className="text-xs text-neutral-500">
          No holidays entered for {year}. Add them all from the official list, Poya days included.
        </p>
      ) : (
        <ul className="divide-y divide-neutral-100 border-y border-neutral-100">
          {holidays.map((h) => (
            <li key={h.id} className="py-2.5 min-h-12 flex items-center justify-between gap-3 text-xs">
              <div>
                <span className="font-semibold text-[#171717]">{h.name}</span>
                <span className="text-neutral-500"> · {fullDateLabel(h.day)}</span>
              </div>
              {h.day >= today && (
                <button
                  type="button"
                  disabled={busy}
                  aria-label={`Remove ${h.name}, ${fullDateLabel(h.day)}`}
                  onClick={() => remove(h)}
                  className={smallButton}
                >
                  Remove
                </button>
              )}
            </li>
          ))}
        </ul>
      )}

      <form onSubmit={add} className="space-y-3">
        <h3 className="text-xs font-bold text-[#171717]">Add a holiday</h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 items-end">
          <label className={labelClass}>
            Date
            <input
              type="date"
              required
              min={today}
              max={`${nextYear}-12-31`}
              value={form.day}
              onChange={(e) => setForm({ ...form, day: e.target.value })}
              className={inputClass}
            />
          </label>
          <label className={labelClass}>
            Holiday name
            <input
              required
              minLength={2}
              maxLength={100}
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
              className={inputClass}
            />
          </label>
        </div>
        <button type="submit" disabled={busy} className={buttonClass}>Add holiday</button>
      </form>
    </SettingsCard>
  );
};
