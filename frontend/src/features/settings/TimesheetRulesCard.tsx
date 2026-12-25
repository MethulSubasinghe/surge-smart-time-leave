import React, { useEffect, useState } from "react";
import { ApiError, apiRequest } from "../../shared/api/client";
import type { VarianceSettings } from "../../shared/types";
import { buttonClass, inputClass, SettingsCard } from "./SettingsCard";
import { useCardAction } from "./useCardAction";

export const TimesheetRulesCard: React.FC = () => {
  const [form, setForm] = useState<{ hours: string; percent: string } | null>(null); // null until loaded
  const { busy, error, notice, setError, run } = useCardAction();

  const show = (s: VarianceSettings) => setForm({ hours: String(s.hours), percent: String(s.percent) });

  useEffect(() => {
    apiRequest<VarianceSettings>("/api/settings/variance")
      .then(show)
      .catch((err) => setError(err instanceof ApiError ? err.detail : "Unable to load the timesheet rules."));
  }, [setError]);

  const save = (e: React.FormEvent) => {
    e.preventDefault();
    if (!form) return;
    void run(async () => {
      show(
        await apiRequest<VarianceSettings>("/api/settings/variance", {
          method: "PUT",
          body: JSON.stringify({ hours: Number(form.hours), percent: Number(form.percent) }),
        })
      );
      return "Timesheet rules saved.";
    }, "Failed to save the timesheet rules.");
  };

  return (
    <SettingsCard
      id="timesheet-rules"
      title="Timesheet rules"
      help="An employee must give a reason when a project's actual hours differ from its planned hours by more than either limit. When 0 hours are planned, only the hours limit applies."
      error={error}
      notice={notice}
    >
      {form ? (
        <form onSubmit={save} className="grid grid-cols-1 sm:grid-cols-[1fr_1fr_auto] gap-3 items-end">
          <label className="block text-xs font-semibold text-neutral-700">
            Difference in hours
            <input
              type="number"
              required
              min={0}
              max={60}
              step={0.25}
              value={form.hours}
              onChange={(e) => setForm({ ...form, hours: e.target.value })}
              className={inputClass}
            />
          </label>
          <label className="block text-xs font-semibold text-neutral-700">
            Difference in % of planned hours
            <input
              type="number"
              required
              min={0}
              max={100}
              step={1}
              value={form.percent}
              onChange={(e) => setForm({ ...form, percent: e.target.value })}
              className={inputClass}
            />
          </label>
          <button
            type="submit"
            disabled={busy}
            className={buttonClass}
          >
            {busy ? "Saving..." : "Save"}
          </button>
        </form>
      ) : (
        !error && <p className="text-xs text-neutral-500">Loading...</p>
      )}
    </SettingsCard>
  );
};
