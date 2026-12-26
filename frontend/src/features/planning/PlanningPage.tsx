import React, { useCallback, useEffect, useState } from "react";
import { CalendarRange, X } from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { WeekPicker } from "../../shared/components/WeekPicker";
import { dateLabel, saturdayOf, todayInColombo } from "../../shared/dates";
import type { MemberAllocation, Project, ProjectAllocations } from "../../shared/types";
import { useAuth } from "../auth/AuthContext";
import { PlannedVsActual } from "../reports/PlannedVsActual";
import { TeamCapacity } from "../reports/TeamCapacity";

const toHours = (text: string) => (text === "" ? null : Number(text)); // empty = not set, 0 is a value

const VIEWS = {
  hours: {
    label: "Planned hours",
    help: "Hours planned for each project member, week by week (Saturday to Friday). Only the project's manager can change them.",
  },
  capacity: {
    label: "Team capacity",
    help: "Who is available in a week (Saturday to Friday), after public holidays and approved leave.",
  },
  actual: {
    label: "Planned vs actual",
    help: "Hours planned on a project next to the hours that were worked and approved.",
  },
};
type View = keyof typeof VIEWS;

export const PlanningPage: React.FC = () => {
  const { user } = useAuth();
  const [view, setView] = useState<View>("hours");
  const [allProjects, setAllProjects] = useState<Project[] | null>(null);
  const [projectId, setProjectId] = useState("");
  const [weekStart, setWeekStart] = useState(() => saturdayOf(todayInColombo()));
  const [data, setData] = useState<ProjectAllocations | null>(null);
  const [drafts, setDrafts] = useState<Record<string, string>>({}); // user_id -> text typed since the last load
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    apiRequest<Project[]>("/api/projects")
      .then((list) => {
        setAllProjects(list);
        setProjectId(list.find((p) => p.status === "active")?.id ?? "");
      })
      .catch((err) => setError(err instanceof ApiError ? err.detail : "Unable to load projects."));
  }, []);

  const projects = allProjects?.filter((p) => p.status === "active");
  // The server refuses these reports to Leadership, who do see the planned hours.
  const canSeeReports = user?.capabilities.can_create_projects || user?.capabilities.is_project_manager;
  // Closed projects keep their hours; one that was never approved has none.
  const reportProjects = allProjects?.filter((p) => p.status === "active" || p.status === "closed") ?? null;

  // isLive drops a response that lands after the user moved to another project or week.
  const loadData = useCallback(async (isLive: () => boolean) => {
    if (!projectId || view !== "hours") return;
    setLoading(true);
    setError(null);
    try {
      const res = await apiRequest<ProjectAllocations>(`/api/projects/${projectId}/allocations?week_start=${weekStart}`);
      if (isLive()) setData(res);
    } catch (err) {
      if (isLive()) setError(err instanceof ApiError ? err.detail : "Unable to load the planned hours.");
    } finally {
      if (isLive()) setLoading(false);
    }
  }, [projectId, weekStart, view]);

  useEffect(() => {
    let live = true;
    void loadData(() => live);
    return () => {
      live = false;
    };
  }, [loadData]);

  const project = projects?.find((p) => p.id === projectId);
  const editable = project !== undefined && project.project_manager_id === user?.id;
  const members = data?.members ?? [];
  const draftHours = (m: MemberAllocation) => (m.user_id in drafts ? toHours(drafts[m.user_id]) : m.hours);
  const changed = members.filter((m) => draftHours(m) !== m.hours);

  const switchTo = (apply: () => void) => {
    if (
      changed.length > 0 &&
      !window.confirm("Your changes are not saved and will be lost if you switch. Switch without saving?")
    )
      return;
    apply();
    setData(null);
    setDrafts({});
    setNotice(null);
  };

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (changed.length === 0) return;
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      setData(
        await apiRequest<ProjectAllocations>(`/api/projects/${projectId}/allocations?week_start=${weekStart}`, {
          method: "PUT",
          body: JSON.stringify(changed.map((m) => ({ user_id: m.user_id, hours: draftHours(m) }))),
        })
      );
      setDrafts({});
      setNotice(`Planned hours saved for the week of ${dateLabel(weekStart)}.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to save the planned hours.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="bg-white rounded-2xl border border-neutral-200/90 p-6 sm:p-7 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div className="flex items-start gap-4">
          <span className="w-1.5 self-stretch rounded-full bg-[#E91D27] shrink-0" />
          <div>
            <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-[0.14em] text-[#E91D27] mb-1">
              <CalendarRange className="w-3.5 h-3.5" />
              Weekly hours
            </div>
            <h1 className="font-display text-2xl font-extrabold text-[#171717]">Planning</h1>
            <p className="text-sm text-neutral-500 mt-1 max-w-2xl">
              {VIEWS[view].help}
            </p>
          </div>
        </div>
        {/* The fieldset stops a switch while a save is on its way. */}
        {view === "hours" && (
          <fieldset disabled={saving} className="min-w-0 lg:shrink-0">
            <legend className="sr-only">Week</legend>
            <WeekPicker weekStart={weekStart} onChange={(week) => switchTo(() => setWeekStart(week))} allowFuture />
          </fieldset>
        )}
      </div>

      {canSeeReports && (
        <fieldset disabled={saving} className="min-w-0">
          <legend className="sr-only">View</legend>
          <div className="inline-flex flex-wrap gap-1 rounded-2xl bg-neutral-200/60 p-1">
            {(Object.keys(VIEWS) as View[]).map((v) => (
              <button
                key={v}
                type="button"
                aria-pressed={v === view}
                onClick={() =>
                  v !== view &&
                  switchTo(() => {
                    setView(v);
                    if (allProjects) setError(null); // without them the message is about every view
                  })
                }
                className={`rounded-full px-4 py-1.5 text-xs font-semibold cursor-pointer transition-colors ${
                  v === view ? "bg-[#171717] text-white" : "text-neutral-600 hover:text-[#171717]"
                }`}
              >
                {VIEWS[v].label}
              </button>
            ))}
          </div>
        </fieldset>
      )}

      {error && (
        <div role="alert" className="rounded-xl bg-red-50 border border-red-200 px-4 py-3 text-sm text-[#E91D27] flex items-center justify-between gap-3">
          <span>{error}</span>
          <button type="button" aria-label="Dismiss error" onClick={() => setError(null)} className="cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}
      {notice && (
        <div role="status" className="rounded-xl bg-emerald-50 border border-emerald-200 px-4 py-3 text-sm text-emerald-800 flex items-center justify-between gap-3">
          <span>{notice}</span>
          <button type="button" aria-label="Dismiss message" onClick={() => setNotice(null)} className="cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {view === "capacity" ? (
        <TeamCapacity projects={reportProjects} />
      ) : view === "actual" ? (
        <PlannedVsActual projects={reportProjects} />
      ) : projects?.length === 0 ? (
        <div className="bg-white rounded-2xl border border-neutral-200/90 p-10 text-center text-sm text-neutral-500">
          No active projects to plan.
        </div>
      ) : (
        <form onSubmit={save} className="bg-white rounded-2xl border border-neutral-200/90 overflow-hidden">
          <div className="p-4 flex flex-wrap items-center gap-3 border-b border-neutral-200 text-xs">
            <label htmlFor="planning-project" className="font-semibold text-neutral-700">
              Project
            </label>
            <select
              id="planning-project"
              value={projectId}
              disabled={saving || !projects}
              onChange={(e) => {
                const id = e.target.value;
                switchTo(() => setProjectId(id));
              }}
              className="rounded-xl border border-neutral-200 px-3 py-2 bg-white max-w-full focus:outline-none focus:border-[#171717]"
            >
              {projects?.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} ({p.code})
                </option>
              ))}
            </select>
            {project && !editable && (
              <span className="text-neutral-500">View only. {project.project_manager_name} manages this project.</span>
            )}
          </div>

          {/* relative keeps the sr-only header inside the scroller; without it the page itself scrolls sideways. */}
          <div className="relative overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="bg-[#F7F7F8] text-left text-[11px] uppercase tracking-wider text-neutral-500">
                <tr>
                  <th scope="col" className="px-4 py-3 font-semibold">Member</th>
                  <th scope="col" className="px-4 py-3 font-semibold text-right">Weekly hours</th>
                  <th scope="col" className="px-4 py-3 font-semibold text-right">This project</th>
                  <th scope="col" className="px-4 py-3 font-semibold text-right">Total, all projects</th>
                  <th scope="col" className="px-4 py-3 font-semibold w-1/3">
                    <span className="sr-only">Warning</span>
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-neutral-100">
                {members.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="px-4 py-6 text-center text-neutral-500">
                      {data
                        ? "No members on this project in this week."
                        : loading || (!projects && !error)
                        ? "Loading..."
                        : "Planned hours could not be loaded."}
                    </td>
                  </tr>
                ) : (
                  members.map((m) => {
                    const total = m.total_allocated_hours - (m.hours ?? 0) + (draftHours(m) ?? 0);
                    const over = Number((total - m.weekly_capacity_hours).toFixed(2));
                    return (
                      <tr key={m.user_id}>
                        <th scope="row" className="px-4 py-3 text-left font-semibold text-[#171717]">{m.user_name}</th>
                        <td className="px-4 py-3 text-right tabular-nums">{m.weekly_capacity_hours}h</td>
                        <td className="px-4 py-3 text-right tabular-nums">
                          {editable ? (
                            <input
                              type="number"
                              min={0}
                              max={60}
                              step={0.25}
                              disabled={saving}
                              placeholder="not set"
                              aria-label={`Planned hours for ${m.user_name}`}
                              aria-describedby={over > 0 ? `over-${m.user_id}` : undefined}
                              value={drafts[m.user_id] ?? m.hours ?? ""}
                              onChange={(e) => setDrafts({ ...drafts, [m.user_id]: e.target.value })}
                              className="w-24 rounded-lg border border-neutral-300 px-2 py-1 text-right focus:outline-none focus:border-[#171717]"
                            />
                          ) : m.hours === null ? (
                            <span className="text-neutral-500">not set</span>
                          ) : (
                            `${m.hours}h`
                          )}
                        </td>
                        <td className={`px-4 py-3 text-right tabular-nums font-semibold ${over > 0 ? "text-amber-800" : "text-[#171717]"}`}>
                          {total}h
                        </td>
                        <td className="px-4 py-3">
                          {over > 0 && (
                            <span id={`over-${m.user_id}`} className="inline-block px-2 py-0.5 rounded bg-amber-50 text-amber-800 border border-amber-200">
                              {over}h over their weekly hours
                            </span>
                          )}
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>

          {editable && members.length > 0 && (
            <div className="p-4 border-t border-neutral-200 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 text-xs">
              <span role="status" className={changed.length > 0 ? "font-semibold text-amber-800" : "text-neutral-500"}>
                {changed.length > 0
                  ? `${changed.length} unsaved ${changed.length === 1 ? "change" : "changes"}. Unsaved hours are lost when you switch week or project or leave this page.`
                  : "Leave a box empty when nothing is planned yet. 0 means no hours are expected."}
              </span>
              <button
                type="submit"
                disabled={saving || changed.length === 0}
                className="shrink-0 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white font-semibold px-5 py-2.5 transition-colors cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {saving ? "Saving..." : "Save planned hours"}
              </button>
            </div>
          )}
        </form>
      )}
    </div>
  );
};
