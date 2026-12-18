import React, { useCallback, useEffect, useState } from "react";
import {
  Archive,
  CheckCircle2,
  ExternalLink,
  FolderKanban,
  GitBranch,
  RefreshCw,
  Search,
  UserCheck,
  Users,
  X,
} from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import type {
  DepartmentCode,
  JiraAutoSyncResult,
  OrgConnectionPublicStatus,
  Project,
  ProjectStatus,
} from "../../shared/types";
import { useAuth } from "../auth/AuthContext";
import { ProjectTeamDrawer } from "./ProjectTeamDrawer";

const SECTOR_OPTIONS: { code: DepartmentCode; label: string }[] = [
  { code: "design", label: "Design" },
  { code: "marketing", label: "Marketing" },
  { code: "technology", label: "Technology" },
  { code: "robotics", label: "Robotics" },
];

const STATUS_META: Record<ProjectStatus, { label: string; className: string }> = {
  active: {
    label: "Active • Synced from Jira",
    className: "bg-emerald-50 text-emerald-700 border border-emerald-200",
  },
  archived: {
    label: "Archived",
    className: "bg-neutral-100 text-neutral-600 border border-neutral-200",
  },
};

export const ProjectsPage: React.FC = () => {
  const { user: currentUser } = useAuth();
  const [projects, setProjects] = useState<Project[]>([]);
  const [worktools, setWorktools] = useState<OrgConnectionPublicStatus[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [autoSyncing, setAutoSyncing] = useState(false);
  const [syncingId, setSyncingId] = useState<string | null>(null);
  const [teamDrawerProject, setTeamDrawerProject] = useState<Project | null>(null);

  // Filters
  const [sectorFilter, setSectorFilter] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("active");
  const [search, setSearch] = useState("");

  const [githubRepos, setGithubRepos] = useState<string[]>([]);

  // Link GitHub Repo modal
  const [repoTarget, setRepoTarget] = useState<Project | null>(null);
  const [repoValue, setRepoValue] = useState("");

  const caps = currentUser?.capabilities;
  const isLeadership = currentUser?.role === "leadership";
  const isSectorManager = Boolean(caps?.can_import_jira_projects);
  const isPm = Boolean(caps?.is_project_manager);

  const jiraStatus = worktools.find((w) => w.provider === "jira");
  const githubStatus = worktools.find((w) => w.provider === "github");
  const jiraConnected = jiraStatus?.status === "connected";

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams();
      if (sectorFilter) params.set("department_code", sectorFilter);
      if (statusFilter) params.set("status", statusFilter);
      if (search.trim()) params.set("search", search.trim());

      const [projectList, toolList] = await Promise.all([
        apiRequest<Project[]>(`/api/projects?${params.toString()}`),
        apiRequest<OrgConnectionPublicStatus[]>("/api/integrations/org/status"),
      ]);
      setProjects(projectList);
      setWorktools(toolList);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to load projects.");
    } finally {
      setLoading(false);
    }
  }, [sectorFilter, statusFilter, search]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  if (!currentUser || !caps) return null;

  const activeProjects = projects.filter((p) => p.status === "active");

  const handleSyncFromJira = async (project: Project) => {
    setSyncingId(project.id);
    setError(null);
    setNotice(null);
    try {
      const refreshed = await apiRequest<Project>(`/api/projects/${project.id}/sync-jira`, {
        method: "POST",
      });
      setNotice(`Synced ${refreshed.code} (${refreshed.name}) from Jira Cloud.`);
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to refresh project from Jira.");
    } finally {
      setSyncingId(null);
    }
  };

  const handleAutoSyncJira = async () => {
    setAutoSyncing(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiRequest<JiraAutoSyncResult>("/api/projects/auto-sync-jira", {
        method: "POST",
      });
      const unmatchedNote =
        res.unmatched_keys.length > 0
          ? ` (${res.unmatched_keys.join(", ")} had no matching Atlassian team/sector — use Import from Jira to claim manually)`
          : "";
      setNotice(
        `Jira auto-sync complete: ${res.imported_count} imported, ${res.updated_count} updated${unmatchedNote}.`
      );
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to auto-sync Jira projects.");
    } finally {
      setAutoSyncing(false);
    }
  };

  const openRepoModal = async (project: Project) => {
    setRepoTarget(project);
    setRepoValue(project.github_repo || "");
    if (githubRepos.length === 0 && githubStatus?.status === "connected") {
      apiRequest<string[]>("/api/projects/github-repos")
        .then(setGithubRepos)
        .catch(() => {});
    }
  };

  const handleSaveGithubRepo = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!repoTarget) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await apiRequest<Project>(`/api/projects/${repoTarget.id}/github-repo`, {
        method: "PATCH",
        body: JSON.stringify({ github_repo: repoValue.trim() }),
      });
      setRepoTarget(null);
      setNotice(
        updated.github_repo
          ? `Linked ${updated.github_repo} to Jira project ${updated.code}.`
          : `Unlinked GitHub repository from ${updated.code}.`
      );
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to update GitHub repository.");
    } finally {
      setBusy(false);
    }
  };

  const handleArchiveProject = async (project: Project) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<Project>(`/api/projects/${project.id}`, {
        method: "DELETE",
      });
      setNotice(`Archived ${project.code} in Surge (the project remains untouched in Jira).`);
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to archive project.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header Banner */}
      <div className="bg-white rounded-2xl border border-neutral-200/90 p-6 sm:p-7 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div className="flex items-start gap-4">
          <span className="w-1.5 self-stretch rounded-full bg-[#E91D27] shrink-0" />
          <div>
            <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-[0.14em] text-[#E91D27] mb-1">
              <FolderKanban className="w-3.5 h-3.5" />
              {isLeadership
                ? "Cross-Sector Jira Portfolio"
                : isSectorManager
                ? `${currentUser.department_name} Sector • Jira Source of Truth`
                : "Assigned Jira Projects"}
            </div>
            <h1 className="font-display text-2xl font-extrabold text-[#171717]">
              {isLeadership
                ? "Jira Projects"
                : isSectorManager
                ? "Jira Projects"
                : "My Projects"}
            </h1>
            <p className="text-sm text-neutral-500 mt-1 max-w-2xl">
              Projects, teams, and PMs sync from Jira. Link a GitHub repository if not matched automatically.
            </p>
          </div>
        </div>

        {(isSectorManager || isLeadership || isPm) && (
          <button
            type="button"
            disabled={autoSyncing || !jiraConnected}
            onClick={() => void handleAutoSyncJira()}
            className="inline-flex items-center gap-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-5 py-2.5 transition cursor-pointer disabled:opacity-40 shrink-0 self-start lg:self-center"
          >
            <RefreshCw className={`w-4 h-4 ${autoSyncing ? "animate-spin" : ""}`} />
            {autoSyncing ? "Syncing..." : "Sync from Jira"}
          </button>
        )}
      </div>

      {/* Worktool Source Status Bar */}
      <div className="bg-white rounded-2xl border border-neutral-200/90 px-5 py-3.5 flex flex-wrap items-center justify-between gap-3 text-xs">
        <div className="flex flex-wrap items-center gap-3">
          <span className="font-semibold text-[#171717]">Connected Sources:</span>
          <span
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full font-semibold ${
              jiraConnected
                ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                : "bg-amber-50 text-amber-800 border border-amber-200"
            }`}
          >
            <span
              className={`w-1.5 h-1.5 rounded-full ${
                jiraConnected ? "bg-emerald-500" : "bg-amber-500"
              }`}
            />
            Jira Cloud:{" "}
            {jiraConnected
              ? jiraStatus?.target_label || "Connected"
              : "Not Connected (Ask IT under Worktools & Access)"}
          </span>
          <span
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full font-semibold ${
              githubStatus?.status === "connected"
                ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                : "bg-neutral-100 text-neutral-600 border border-neutral-200"
            }`}
          >
            <GitBranch className="w-3 h-3" />
            GitHub Org:{" "}
            {githubStatus?.status === "connected"
              ? githubStatus.target_label || "Connected"
              : "Not Connected"}
          </span>
        </div>
        <div className="text-neutral-500 tabular-nums">
          <span className="font-semibold text-[#171717]">{activeProjects.length}</span> active
          project(s) tracked
        </div>
      </div>

      {error && (
        <div className="rounded-xl bg-red-50 border border-red-200 text-[#E91D27] px-4 py-3 text-xs font-medium">
          {error}
        </div>
      )}
      {notice && (
        <div className="rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 px-4 py-3 text-xs font-medium flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{notice}</span>
        </div>
      )}

      {/* Search & Filter Bar */}
      <div className="bg-white rounded-2xl border border-neutral-200/90 p-4 flex flex-col sm:flex-row gap-3 items-stretch sm:items-center justify-between">
        <div className="relative flex-1 max-w-md">
          <Search className="w-4 h-4 text-neutral-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search by Jira key, project name, lead, or GitHub repo..."
            className="w-full rounded-xl border border-neutral-200 pl-9 pr-3 py-2 text-xs focus:outline-none focus:border-[#171717]"
          />
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {isLeadership && (
            <select
              value={sectorFilter}
              onChange={(e) => setSectorFilter(e.target.value)}
              className="rounded-xl border border-neutral-200 px-3 py-2 text-xs bg-white focus:outline-none focus:border-[#171717]"
            >
              <option value="">All Client Sectors</option>
              {SECTOR_OPTIONS.map((s) => (
                <option key={s.code} value={s.code}>
                  {s.label}
                </option>
              ))}
            </select>
          )}
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded-xl border border-neutral-200 px-3 py-2 text-xs bg-white focus:outline-none focus:border-[#171717]"
          >
            <option value="active">Active Projects</option>
            <option value="archived">Archived Projects</option>
            <option value="">All Statuses</option>
          </select>
        </div>
      </div>

      {/* Project Cards */}
      {loading ? (
        <div className="bg-white rounded-2xl border border-neutral-200/90 p-12 text-center text-sm text-neutral-500">
          Loading Jira-synced projects...
        </div>
      ) : projects.length === 0 ? (
        <div className="bg-white rounded-2xl border border-neutral-200/90 p-12 text-center space-y-2">
          <FolderKanban className="w-8 h-8 text-neutral-300 mx-auto" />
          <p className="font-display text-base font-bold text-[#171717]">
            No Jira projects synced yet
          </p>
          <p className="text-xs text-neutral-500 max-w-md mx-auto">
            {jiraConnected
              ? "Click 'Sync from Jira' above to pull projects, teams, and PMs from Jira."
              : "Ask IT to connect Jira under Worktools & Access first."}
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4">
          {projects.map((project) => {
            const meta = STATUS_META[project.status];
            const canManageThisSector =
              isSectorManager && project.department_code === currentUser.department_code;
            const isSyncingThis = syncingId === project.id;

            return (
              <div
                key={project.id}
                className="bg-white rounded-2xl border border-neutral-200/90 p-6 space-y-4"
              >
                <div className="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-4">
                  <div className="space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-bold px-2.5 py-0.5 rounded-md bg-[#171717] text-white">
                        {project.code}
                      </span>
                      <span
                        className={`text-[11px] font-semibold px-2.5 py-0.5 rounded-full ${meta.className}`}
                      >
                        {meta.label}
                      </span>
                      <span className="text-[11px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-[#E91D27]/10 text-[#E91D27]">
                        {project.department_name}
                      </span>
                      {project.jira_project_type && (
                        <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-neutral-100 text-neutral-600 capitalize">
                          Jira {project.jira_project_type}
                        </span>
                      )}
                      {project.jira_url && (
                        <a
                          href={project.jira_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-[11px] font-semibold text-neutral-500 hover:text-[#E91D27]"
                        >
                          Open in Jira
                          <ExternalLink className="w-3 h-3" />
                        </a>
                      )}
                    </div>

                    <h3 className="font-display text-lg font-extrabold text-[#171717]">
                      {project.name}
                    </h3>
                    {project.description && (
                      <p className="text-xs text-neutral-600 max-w-3xl leading-relaxed">
                        {project.description}
                      </p>
                    )}
                  </div>

                  {/* Action Buttons */}
                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    {project.status === "active" && (
                      <button
                        type="button"
                        onClick={() => setTeamDrawerProject(project)}
                        className="inline-flex items-center gap-1.5 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-3.5 py-1.5 transition cursor-pointer"
                      >
                        <Users className="w-3.5 h-3.5" />
                        Team &amp; Access ({project.member_count})
                        {project.pending_access_request_count > 0 && (
                          <span className="ml-0.5 px-1.5 py-0.2 rounded-full bg-amber-400 text-[#171717] text-[10px] font-bold">
                            {project.pending_access_request_count}
                          </span>
                        )}
                      </button>
                    )}

                    {(canManageThisSector || isLeadership || isPm) && project.status === "active" && (
                      <>
                        <button
                          type="button"
                          disabled={isSyncingThis}
                          onClick={() => void handleSyncFromJira(project)}
                          className="inline-flex items-center gap-1.5 rounded-full border border-neutral-200 hover:border-[#171717] text-[#171717] text-xs font-semibold px-3.5 py-1.5 transition cursor-pointer disabled:opacity-50"
                        >
                          <RefreshCw className={`w-3.5 h-3.5 ${isSyncingThis ? "animate-spin" : ""}`} />
                          {isSyncingThis ? "Syncing..." : "Sync Jira"}
                        </button>
                        <button
                          type="button"
                          onClick={() => void openRepoModal(project)}
                          className="inline-flex items-center gap-1.5 rounded-full border border-neutral-200 hover:border-[#171717] text-[#171717] text-xs font-semibold px-3.5 py-1.5 transition cursor-pointer"
                        >
                          <GitBranch className="w-3.5 h-3.5" />
                          {project.github_repo ? "Change Repo" : "Link GitHub Repo"}
                        </button>
                      </>
                    )}

                    {canManageThisSector && project.status === "active" && (
                      <>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleArchiveProject(project)}
                          className="inline-flex items-center gap-1.5 rounded-full border border-neutral-200 hover:border-[#E91D27] hover:text-[#E91D27] text-neutral-600 text-xs font-semibold px-3 py-1.5 transition cursor-pointer disabled:opacity-50"
                        >
                          <Archive className="w-3.5 h-3.5" />
                          Archive
                        </button>
                      </>
                    )}
                  </div>
                </div>

                {/* Metadata Grid */}
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-3 border-t border-neutral-100 text-xs">
                  <div className="flex items-start gap-2">
                    <UserCheck className="w-4 h-4 text-[#E91D27] mt-0.5 shrink-0" />
                    <div>
                      <div className="text-[11px] font-semibold text-neutral-400 uppercase">
                        Project Manager
                      </div>
                      <div className="font-semibold text-[#171717]">
                        {project.project_manager_name}
                      </div>
                      {project.project_manager_email && (
                        <div className="text-neutral-500">{project.project_manager_email}</div>
                      )}
                    </div>
                  </div>

                  <div className="flex items-start gap-2">
                    <GitBranch className="w-4 h-4 text-neutral-400 mt-0.5 shrink-0" />
                    <div>
                      <div className="text-[11px] font-semibold text-neutral-400 uppercase">
                        Linked GitHub Repo
                      </div>
                      <div className="font-semibold text-[#171717] font-mono">
                        {project.github_repo || "Not linked"}
                      </div>
                    </div>
                  </div>

                  <div className="flex items-start gap-2">
                    <RefreshCw className="w-4 h-4 text-neutral-400 mt-0.5 shrink-0" />
                    <div>
                      <div className="text-[11px] font-semibold text-neutral-400 uppercase">
                        Last Jira Sync
                      </div>
                      <div className="font-semibold text-[#171717]">
                        {new Date(project.last_synced_at).toLocaleString()}
                      </div>
                    </div>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Modal: Link / Update GitHub Repository */}
      {repoTarget && (
        <div className="fixed inset-0 z-50 bg-black/40 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 max-w-md w-full p-6 shadow-xl">
            <div className="flex items-center justify-between mb-3">
              <h2 className="font-display text-lg font-bold text-[#171717]">
                Link GitHub Repository
              </h2>
              <button
                type="button"
                onClick={() => setRepoTarget(null)}
                className="p-1.5 rounded-full hover:bg-neutral-100 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-xs text-neutral-500 mb-4">
              Map an organization GitHub repository to Jira project{" "}
              <span className="font-mono font-semibold text-[#171717]">{repoTarget.code}</span> so
              GitHub commits &amp; PRs group under this project on Pre-filled Timesheets.
            </p>
            <form onSubmit={handleSaveGithubRepo} className="space-y-4">
              <div>
                <label className="block text-xs font-semibold text-neutral-700 mb-1">
                  GitHub Repository (leave blank to unlink)
                </label>
                <input
                  type="text"
                  list="org-github-repos-edit"
                  placeholder="org-name/repo-name"
                  value={repoValue}
                  onChange={(e) => setRepoValue(e.target.value)}
                  className="w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs font-mono focus:outline-none focus:border-[#171717]"
                />
                <datalist id="org-github-repos-edit">
                  {githubRepos.map((repo) => (
                    <option key={repo} value={repo} />
                  ))}
                </datalist>
              </div>
              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setRepoTarget(null)}
                  className="rounded-full border border-neutral-200 px-4 py-2 text-xs font-semibold text-neutral-600 hover:bg-neutral-50 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-5 py-2 transition cursor-pointer disabled:opacity-50"
                >
                  {busy ? "Saving..." : "Save Repository Link"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Jira Team & PM -> IT Resource Access Drawer */}
      {teamDrawerProject && (
        <ProjectTeamDrawer
          project={teamDrawerProject}
          onClose={() => setTeamDrawerProject(null)}
          onChanged={() => void loadData()}
        />
      )}
    </div>
  );
};
