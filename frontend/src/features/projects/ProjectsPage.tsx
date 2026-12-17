import React, { useCallback, useEffect, useState } from "react";
import {
  Archive,
  Briefcase,
  CheckCircle2,
  CloudDownload,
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
  JiraCatalogProject,
  OrgConnectionPublicStatus,
  Project,
  ProjectManagerOption,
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
  const [sectorPms, setSectorPms] = useState<ProjectManagerOption[]>([]);
  const [worktools, setWorktools] = useState<OrgConnectionPublicStatus[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [syncingId, setSyncingId] = useState<string | null>(null);
  const [teamDrawerProject, setTeamDrawerProject] = useState<Project | null>(null);

  // Filters
  const [sectorFilter, setSectorFilter] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("active");
  const [search, setSearch] = useState("");

  // Import from Jira modal state
  const [showImportModal, setShowImportModal] = useState(false);
  const [catalogLoading, setCatalogLoading] = useState(false);
  const [catalogError, setCatalogError] = useState<string | null>(null);
  const [jiraCatalog, setJiraCatalog] = useState<JiraCatalogProject[]>([]);
  const [githubRepos, setGithubRepos] = useState<string[]>([]);
  const [selectedJiraKey, setSelectedJiraKey] = useState<string>("");
  const [importPmId, setImportPmId] = useState<string>("");
  const [importGithubRepo, setImportGithubRepo] = useState<string>("");

  // Reassign PM & Link GitHub Repo modals
  const [reassignTarget, setReassignTarget] = useState<Project | null>(null);
  const [reassignPmId, setReassignPmId] = useState("");
  const [reassignReason, setReassignReason] = useState("");

  const [repoTarget, setRepoTarget] = useState<Project | null>(null);
  const [repoValue, setRepoValue] = useState("");

  const caps = currentUser?.capabilities;
  const isLeadership = currentUser?.role === "leadership";
  const isSectorManager = Boolean(caps?.can_import_jira_projects);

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

      const [projectList, pmList, toolList] = await Promise.all([
        apiRequest<Project[]>(`/api/projects?${params.toString()}`),
        isSectorManager
          ? apiRequest<ProjectManagerOption[]>("/api/projects/sector-pms")
          : Promise.resolve([]),
        apiRequest<OrgConnectionPublicStatus[]>("/api/integrations/org/status"),
      ]);
      setProjects(projectList);
      setSectorPms(pmList);
      setWorktools(toolList);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to load projects.");
    } finally {
      setLoading(false);
    }
  }, [sectorFilter, statusFilter, search, isSectorManager]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  if (!currentUser || !caps) return null;

  const activeProjects = projects.filter((p) => p.status === "active");

  const openImportModal = async () => {
    setError(null);
    setNotice(null);
    setCatalogError(null);
    setSelectedJiraKey("");
    setImportPmId(sectorPms[0]?.id ?? "");
    setImportGithubRepo("");
    setShowImportModal(true);
    setCatalogLoading(true);
    try {
      const [catalog, repos] = await Promise.all([
        apiRequest<JiraCatalogProject[]>("/api/projects/jira-catalog"),
        apiRequest<string[]>("/api/projects/github-repos").catch(() => []),
      ]);
      setJiraCatalog(catalog);
      setGithubRepos(repos);
      const firstAvailable = catalog.find((p) => !p.already_imported);
      if (firstAvailable) {
        setSelectedJiraKey(firstAvailable.key);
      }
    } catch (err) {
      setJiraCatalog([]);
      setCatalogError(
        err instanceof ApiError
          ? err.detail
          : "Unable to fetch live projects from Surge's connected Jira site."
      );
    } finally {
      setCatalogLoading(false);
    }
  };

  const handleImportJira = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedJiraKey || !importPmId) return;
    setBusy(true);
    setCatalogError(null);
    setNotice(null);
    try {
      const imported = await apiRequest<Project>("/api/projects/import-jira", {
        method: "POST",
        body: JSON.stringify({
          jira_project_key: selectedJiraKey,
          project_manager_id: importPmId,
          github_repo: importGithubRepo.trim(),
        }),
      });
      setShowImportModal(false);
      setNotice(
        `Imported Jira project ${imported.code} (${imported.name}) into ${imported.department_name} under PM ${imported.project_manager_name}.`
      );
      await loadData();
    } catch (err) {
      setCatalogError(err instanceof ApiError ? err.detail : "Failed to import Jira project.");
    } finally {
      setBusy(false);
    }
  };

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

  const handleReassignPm = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!reassignTarget) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await apiRequest<Project>(`/api/projects/${reassignTarget.id}/pm`, {
        method: "PATCH",
        body: JSON.stringify({
          project_manager_id: reassignPmId,
          reason: reassignReason.trim(),
        }),
      });
      setReassignTarget(null);
      setReassignReason("");
      setNotice(`Assigned ${updated.project_manager_name} as Project Manager for ${updated.code}.`);
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to reassign Project Manager.");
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

  const selectedCatalogProject = jiraCatalog.find((p) => p.key === selectedJiraKey);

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
                ? "Jira Projects Overview"
                : isSectorManager
                ? "Jira Projects & Team Staffing"
                : "My Assigned Projects"}
            </h1>
            <p className="text-sm text-neutral-500 mt-1 max-w-2xl">
              {isLeadership
                ? "Projects are created and maintained in Jira Cloud. Review synced sector projects, PM assignments, and team rosters across Surge."
                : isSectorManager
                ? `Projects are drawn directly from Surge's connected Jira Cloud site — never created manually here. Import ${currentUser.department_name} projects from Jira, assign a sector PM & team members, and optionally link a GitHub repository.`
                : "View Jira-synced projects assigned to you and request Jira, GitHub, or Calendar access from IT for your project team."}
            </p>
          </div>
        </div>

        {isSectorManager && (
          <button
            type="button"
            onClick={() => void openImportModal()}
            className="inline-flex items-center gap-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-5 py-2.5 transition cursor-pointer shrink-0 self-start lg:self-center"
          >
            <CloudDownload className="w-4 h-4" />
            Import from Jira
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
            No Jira projects imported yet
          </p>
          <p className="text-xs text-neutral-500 max-w-md mx-auto">
            {isSectorManager
              ? jiraConnected
                ? "Click 'Import from Jira' above to pull existing projects from Surge's connected Jira Cloud site and assign a sector PM."
                : "Ask IT to connect Surge's Jira Cloud site under Worktools & Access first, then click 'Import from Jira'."
              : "Projects will appear here once Sector Managers import them from Surge's connected Jira Cloud site."}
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

                    {(canManageThisSector || isLeadership) && project.status === "active" && (
                      <button
                        type="button"
                        disabled={isSyncingThis}
                        onClick={() => void handleSyncFromJira(project)}
                        className="inline-flex items-center gap-1.5 rounded-full border border-neutral-200 hover:border-[#171717] text-[#171717] text-xs font-semibold px-3.5 py-1.5 transition cursor-pointer disabled:opacity-50"
                      >
                        <RefreshCw className={`w-3.5 h-3.5 ${isSyncingThis ? "animate-spin" : ""}`} />
                        {isSyncingThis ? "Syncing..." : "Sync Jira"}
                      </button>
                    )}

                    {canManageThisSector && project.status === "active" && (
                      <>
                        <button
                          type="button"
                          onClick={() => void openRepoModal(project)}
                          className="inline-flex items-center gap-1.5 rounded-full border border-neutral-200 hover:border-[#171717] text-[#171717] text-xs font-semibold px-3.5 py-1.5 transition cursor-pointer"
                        >
                          <GitBranch className="w-3.5 h-3.5" />
                          {project.github_repo ? "Change Repo" : "Link GitHub Repo"}
                        </button>

                        <button
                          type="button"
                          onClick={() => {
                            setReassignTarget(project);
                            setReassignPmId(project.project_manager_id);
                            setReassignReason("");
                          }}
                          className="inline-flex items-center gap-1.5 rounded-full border border-neutral-200 hover:border-[#171717] text-[#171717] text-xs font-semibold px-3.5 py-1.5 transition cursor-pointer"
                        >
                          <UserCheck className="w-3.5 h-3.5" />
                          Reassign PM
                        </button>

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
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 pt-3 border-t border-neutral-100 text-xs">
                  <div className="flex items-start gap-2">
                    <UserCheck className="w-4 h-4 text-[#E91D27] mt-0.5 shrink-0" />
                    <div>
                      <div className="text-[11px] font-semibold text-neutral-400 uppercase">
                        Surge Project Manager
                      </div>
                      <div className="font-semibold text-[#171717]">
                        {project.project_manager_name}
                      </div>
                      <div className="text-neutral-500">{project.project_manager_email}</div>
                    </div>
                  </div>

                  <div className="flex items-start gap-2">
                    <Briefcase className="w-4 h-4 text-neutral-400 mt-0.5 shrink-0" />
                    <div>
                      <div className="text-[11px] font-semibold text-neutral-400 uppercase">
                        Jira Lead &amp; Source ID
                      </div>
                      <div className="font-semibold text-[#171717]">
                        {project.jira_lead_name || "Unassigned in Jira"}
                      </div>
                      <div className="text-neutral-500 font-mono text-[11px]">
                        Jira ID: {project.jira_project_id}
                      </div>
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
                      <div className="text-neutral-500">Used to group GitHub timesheet logs</div>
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
                      <div className="text-neutral-500">Imported by {project.imported_by_name}</div>
                    </div>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Modal: Import Project from Connected Jira Cloud Site (Sector Manager) */}
      {showImportModal && (
        <div className="fixed inset-0 z-50 bg-black/40 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 max-w-2xl w-full p-6 max-h-[90vh] overflow-y-auto shadow-xl">
            <div className="flex items-center justify-between mb-4">
              <div>
                <h2 className="font-display text-lg font-bold text-[#171717]">
                  Import Project from Jira ({currentUser.department_name})
                </h2>
                <p className="text-xs text-neutral-500 mt-0.5">
                  Project key, name, description, and lead are pulled live from Surge&apos;s connected
                  Jira Cloud site. Assign a sector PM and optional GitHub repo below.
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShowImportModal(false)}
                className="p-1.5 rounded-full hover:bg-neutral-100 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {catalogError && (
              <div className="rounded-xl bg-red-50 border border-red-200 text-[#E91D27] px-4 py-3 text-xs font-medium mb-4">
                {catalogError}
              </div>
            )}

            {catalogLoading ? (
              <div className="py-10 text-center text-xs text-neutral-500">
                Fetching live projects from Surge&apos;s Jira Cloud site...
              </div>
            ) : sectorPms.length === 0 ? (
              <div className="rounded-xl bg-amber-50 border border-amber-200 p-4 text-xs text-amber-800">
                No active Project Managers are currently provisioned in {currentUser.department_name}.
                Ask HR &amp; IT to onboard a Project Manager for your sector first.
              </div>
            ) : jiraCatalog.length === 0 ? (
              <div className="rounded-xl bg-amber-50 border border-amber-200 p-4 text-xs text-amber-800 space-y-1">
                <div className="font-bold">No Jira projects available to import</div>
                <div>
                  {jiraConnected
                    ? "Your connected Jira Cloud site returned 0 accessible projects. Create a project in Jira first (or check the IT Jira API token permissions)."
                    : "IT has not connected Surge's Jira Cloud site yet. Ask IT to connect Jira under Worktools & Access first."}
                </div>
              </div>
            ) : (
              <form onSubmit={handleImportJira} className="space-y-4">
                <div>
                  <label className="block text-xs font-semibold text-neutral-700 mb-2">
                    Select Existing Jira Project * ({jiraCatalog.length} found on Jira)
                  </label>
                  <div className="grid grid-cols-1 gap-2 max-h-60 overflow-y-auto pr-1">
                    {jiraCatalog.map((jp) => {
                      const isSelected = selectedJiraKey === jp.key;
                      return (
                        <button
                          key={jp.jira_project_id}
                          type="button"
                          disabled={jp.already_imported}
                          onClick={() => setSelectedJiraKey(jp.key)}
                          className={`text-left rounded-xl border p-3.5 transition ${
                            jp.already_imported
                              ? "bg-neutral-50 border-neutral-200 opacity-60 cursor-not-allowed"
                              : isSelected
                              ? "border-[#E91D27] bg-[#E91D27]/5 cursor-pointer"
                              : "border-neutral-200 hover:border-[#171717] cursor-pointer"
                          }`}
                        >
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-2">
                              <span className="font-mono text-[11px] font-bold px-2 py-0.5 rounded bg-[#171717] text-white">
                                {jp.key}
                              </span>
                              <span className="font-display text-sm font-bold text-[#171717]">
                                {jp.name}
                              </span>
                            </div>
                            {jp.already_imported ? (
                              <span className="text-[10px] font-bold uppercase px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800">
                                Imported ({jp.imported_department_name})
                              </span>
                            ) : (
                              <span className="text-[10px] font-semibold uppercase px-2 py-0.5 rounded-full bg-neutral-100 text-neutral-600">
                                {jp.project_type}
                              </span>
                            )}
                          </div>
                          {jp.description && (
                            <p className="text-[11px] text-neutral-500 mt-1 line-clamp-2">
                              {jp.description}
                            </p>
                          )}
                          <div className="text-[11px] text-neutral-400 mt-1">
                            Jira Lead: {jp.lead_name || "Unassigned"} &bull; ID: {jp.jira_project_id}
                          </div>
                        </button>
                      );
                    })}
                  </div>
                </div>

                {selectedCatalogProject && (
                  <div className="rounded-xl bg-[#F7F7F8] border border-neutral-200 p-3.5 text-xs space-y-1">
                    <div className="font-semibold text-[#171717]">
                      Importing read-only metadata from Jira:
                    </div>
                    <div className="text-neutral-600">
                      <span className="font-mono font-bold text-[#171717]">
                        {selectedCatalogProject.key}
                      </span>{" "}
                      &mdash; {selectedCatalogProject.name} (Lead:{" "}
                      {selectedCatalogProject.lead_name || "None"})
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs font-semibold text-neutral-700 mb-1">
                      Assign Sector Project Manager *
                    </label>
                    <select
                      required
                      value={importPmId}
                      onChange={(e) => setImportPmId(e.target.value)}
                      className="w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs bg-white focus:outline-none focus:border-[#171717]"
                    >
                      {sectorPms.map((pm) => (
                        <option key={pm.id} value={pm.id}>
                          {pm.full_name} ({pm.email})
                        </option>
                      ))}
                    </select>
                  </div>

                  <div>
                    <label className="block text-xs font-semibold text-neutral-700 mb-1">
                      Link GitHub Repository (Optional)
                    </label>
                    <input
                      type="text"
                      list="org-github-repos"
                      placeholder="e.g. surge-org/atlas-api"
                      value={importGithubRepo}
                      onChange={(e) => setImportGithubRepo(e.target.value)}
                      className="w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs font-mono focus:outline-none focus:border-[#171717]"
                    />
                    <datalist id="org-github-repos">
                      {githubRepos.map((repo) => (
                        <option key={repo} value={repo} />
                      ))}
                    </datalist>
                  </div>
                </div>

                <div className="flex items-center justify-end gap-2 pt-2">
                  <button
                    type="button"
                    onClick={() => setShowImportModal(false)}
                    className="rounded-full border border-neutral-200 px-4 py-2 text-xs font-semibold text-neutral-600 hover:bg-neutral-50 cursor-pointer"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={busy || !selectedJiraKey}
                    className="inline-flex items-center gap-1.5 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-5 py-2 transition cursor-pointer disabled:opacity-50"
                  >
                    <CloudDownload className="w-3.5 h-3.5" />
                    {busy ? "Importing..." : "Import Project from Jira"}
                  </button>
                </div>
              </form>
            )}
          </div>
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

      {/* Modal: Reassign Sector PM */}
      {reassignTarget && (
        <div className="fixed inset-0 z-50 bg-black/40 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 max-w-md w-full p-6 shadow-xl">
            <div className="flex items-center justify-between mb-3">
              <h2 className="font-display text-lg font-bold text-[#171717]">
                Reassign Project Manager
              </h2>
              <button
                type="button"
                onClick={() => setReassignTarget(null)}
                className="p-1.5 rounded-full hover:bg-neutral-100 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-xs text-neutral-500 mb-4">
              Select another active Project Manager in {reassignTarget.department_name} for{" "}
              <span className="font-mono font-semibold text-[#171717]">{reassignTarget.code}</span>.
            </p>
            <form onSubmit={handleReassignPm} className="space-y-4">
              <div>
                <label className="block text-xs font-semibold text-neutral-700 mb-1">
                  Project Manager *
                </label>
                <select
                  required
                  value={reassignPmId}
                  onChange={(e) => setReassignPmId(e.target.value)}
                  className="w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs bg-white focus:outline-none focus:border-[#171717]"
                >
                  {sectorPms.map((pm) => (
                    <option key={pm.id} value={pm.id}>
                      {pm.full_name} ({pm.email})
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-semibold text-neutral-700 mb-1">
                  Reason for Reassignment *
                </label>
                <input
                  type="text"
                  required
                  minLength={3}
                  maxLength={255}
                  placeholder="e.g. Balancing Q1 delivery workload"
                  value={reassignReason}
                  onChange={(e) => setReassignReason(e.target.value)}
                  className="w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs focus:outline-none focus:border-[#171717]"
                />
              </div>
              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setReassignTarget(null)}
                  className="rounded-full border border-neutral-200 px-4 py-2 text-xs font-semibold text-neutral-600 hover:bg-neutral-50 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-5 py-2 transition cursor-pointer disabled:opacity-50"
                >
                  {busy ? "Saving..." : "Save Assignment"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Team Staffing & PM -> IT Resource Access Drawer */}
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
