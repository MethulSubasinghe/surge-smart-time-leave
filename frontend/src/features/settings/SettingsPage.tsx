import React, { useEffect, useState } from "react";
import { Settings } from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import type { VarianceSettings } from "../../shared/types";

export const SettingsPage: React.FC = () => (
  <div className="space-y-6">
    <div className="bg-white rounded-2xl border border-neutral-200/90 p-6 sm:p-7 flex items-start gap-4">
      <span className="w-1.5 self-stretch rounded-full bg-[#E91D27] shrink-0" />
      <div>
        <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-[0.14em] text-[#E91D27] mb-1">
          <Settings className="w-3.5 h-3.5" />
          HR
        </div>
        <h1 className="font-display text-2xl font-extrabold text-[#171717]">Settings</h1>
        <p className="text-sm text-neutral-500 mt-1 max-w-2xl">Rules that apply to everyone.</p>
      </div>
    </div>
    <TimesheetRulesCard />
  </div>
);

const inputClass =
  "mt-1 w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs font-normal focus:outline-none focus:border-[#171717]";

const TimesheetRulesCard: React.FC = () => {
  const [form, setForm] = useState<{ hours: string; percent: string } | null>(null); // null until loaded
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const show = (s: VarianceSettings) => setForm({ hours: String(s.hours), percent: String(s.percent) });

  useEffect(() => {
    apiRequest<VarianceSettings>("/api/settings/variance")
      .then(show)
      .catch((err) => setError(err instanceof ApiError ? err.detail : "Unable to load the timesheet rules."));
  }, []);

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!form) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      show(
        await apiRequest<VarianceSettings>("/api/settings/variance", {
          method: "PUT",
          body: JSON.stringify({ hours: Number(form.hours), percent: Number(form.percent) }),
        })
      );
      setNotice("Timesheet rules saved.");
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to save the timesheet rules.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-labelledby="timesheet-rules" className="bg-white rounded-2xl border border-neutral-200/90 p-6 max-w-2xl">
      <h2 id="timesheet-rules" className="font-display text-base font-bold text-[#171717]">Timesheet rules</h2>
      <p className="text-xs text-neutral-500 mt-1">
        An employee must give a reason when a project&apos;s actual hours differ from its planned hours by more than
        either limit. When 0 hours are planned, only the hours limit applies.
      </p>
      {error && (
        <div role="alert" className="mt-4 rounded-xl bg-red-50 border border-red-200 p-3 text-xs text-[#E91D27]">{error}</div>
      )}
      {notice && (
        <div role="status" className="mt-4 rounded-xl bg-emerald-50 border border-emerald-200 p-3 text-xs text-emerald-800">{notice}</div>
      )}
      {form ? (
        <form onSubmit={save} className="mt-4 grid grid-cols-1 sm:grid-cols-[1fr_1fr_auto] gap-3 items-end">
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
            className="rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-5 py-2.5 transition-colors cursor-pointer disabled:opacity-50"
          >
            {busy ? "Saving..." : "Save"}
          </button>
        </form>
      ) : (
        !error && <p className="mt-4 text-xs text-neutral-500">Loading...</p>
      )}
    </section>
  );
};
