import React, { useCallback, useEffect, useState } from "react";
import {
  Briefcase,
  Calendar,
  CheckCircle2,
  FolderKanban,
  FolderPlus,
  Search,
  Send,
  UserCheck,
  Users,
  X,
  XCircle,
} from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import type {
  AccessRequest,
  DepartmentCode,
  Project,
  ProjectManagerOption,
  ProjectMembership,
  ProjectResource,
  ProjectStatus,
  ResourceKind,
  User,
} from "../../shared/types";
import { todayInColombo } from "../../shared/dates";
import { RESOURCE_KIND_LABELS } from "../../shared/types";
import { AccessTypeBadge } from "../access/AccessRequestsPage";
import { useAuth } from "../auth/AuthContext";

const SECTOR_OPTIONS: { code: DepartmentCode; label: string }[] = [
  { code: "design", label: "Design" },
  { code: "marketing", label: "Marketing" },
  { code: "technology", label: "Technology" },
  { code: "robotics", label: "Robotics" },
];

const STATUS_META: Record<ProjectStatus, { label: string; className: string }> = {
  pending_approval: {
    label: "Pending Leadership",
    className: "bg-amber-50 text-amber-700 border border-amber-200",
  },
  active: {
    label: "Active",
    className: "bg-emerald-50 text-emerald-700 border border-emerald-200",
  },
  rejected: {
    label: "Rejected",
    className: "bg-red-50 text-[#E91D27] border border-red-200",
  },
  cancelled: {
    label: "Cancelled",
    className: "bg-neutral-100 text-neutral-600 border border-neutral-200",
  },
  closed: {
    label: "Closed",
    className: "bg-neutral-100 text-neutral-600 border border-neutral-200",
  },
};

type ProjectsSubTab = "queue" | "all";

export const ProjectsPage: React.FC = () => {
  const { user: currentUser } = useAuth();
  const [projects, setProjects] = useState<Project[]>([]);
  const [sectorPms, setSectorPms] = useState<ProjectManagerOption[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Filters & Sub-tabs
  const [subTab, setSubTab] = useState<ProjectsSubTab>("all");
  const [sectorFilter, setSectorFilter] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [search, setSearch] = useState("");

  // Modals
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [reviewModal, setReviewModal] = useState<{
    project: Project;
    decision: "approve" | "reject";
  } | null>(null);
  const [reassignTarget, setReassignTarget] = useState<Project | null>(null);
  const [teamTarget, setTeamTarget] = useState<Project | null>(null);
  const [closeTarget, setCloseTarget] = useState<Project | null>(null);
  const [closeReason, setCloseReason] = useState("");
  const [closeError, setCloseError] = useState<string | null>(null);

  // Create form state
  const [createForm, setCreateForm] = useState({
    code: "",
    name: "",
    client_name: "",
    description: "",
    project_manager_id: "",
    start_date: "",
    end_date: "",
    justification: "",
  });

  // Review & Reassign form state
  const [reviewNote, setReviewNote] = useState("");
  const [reassignPmId, setReassignPmId] = useState("");
  const [reassignReason, setReassignReason] = useState("");

  const caps = currentUser?.capabilities;
  const isLeadership = Boolean(caps?.can_approve_projects);
  const isSectorManager = Boolean(caps?.can_create_projects);

  useEffect(() => {
    if (isLeadership) {
      setSubTab("queue");
    } else {
      setSubTab("all");
    }
  }, [isLeadership]);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams();
      if (sectorFilter) params.set("department_code", sectorFilter);
      if (statusFilter) params.set("status", statusFilter);
      if (search.trim()) params.set("search", search.trim());

      const [projectList, pmList] = await Promise.all([
        apiRequest<Project[]>(`/api/projects?${params.toString()}`),
        isSectorManager
          ? apiRequest<ProjectManagerOption[]>("/api/projects/sector-pms")
          : Promise.resolve([]),
      ]);
      setProjects(projectList);
      setSectorPms(pmList);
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

  const pendingProjects = projects.filter((p) => p.status === "pending_approval");
  const activeProjects = projects.filter((p) => p.status === "active");

  const visibleProjects =
    isLeadership && subTab === "queue" ? pendingProjects : projects;

  const openCreateModal = () => {
    setError(null);
    setNotice(null);
    setCreateForm({
      code: "",
      name: "",
      client_name: "",
      description: "",
      project_manager_id: sectorPms[0]?.id ?? "",
      start_date: "",
      end_date: "",
      justification: "",
    });
    setShowCreateModal(true);
  };

  const handleCreateProject = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const created = await apiRequest<Project>("/api/projects", {
        method: "POST",
        body: JSON.stringify({
          code: createForm.code.trim().toUpperCase(),
          name: createForm.name.trim(),
          client_name: createForm.client_name.trim(),
          description: createForm.description.trim(),
          project_manager_id: createForm.project_manager_id,
          start_date: createForm.start_date || null,
          end_date: createForm.end_date || null,
          justification: createForm.justification.trim(),
        }),
      });
      setShowCreateModal(false);
      setNotice(
        `Project creation request ${created.code} (${created.name}) with PM ${created.project_manager_name} has been submitted to Leadership for confirmation.`
      );
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to submit project request.");
    } finally {
      setBusy(false);
    }
  };

  const handleReviewSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!reviewModal) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const reviewed = await apiRequest<Project>(
        `/api/projects/${reviewModal.project.id}/review`,
        {
          method: "POST",
          body: JSON.stringify({
            decision: reviewModal.decision,
            review_note: reviewNote.trim(),
          }),
        }
      );
      setReviewModal(null);
      setReviewNote("");
      setNotice(
        reviewed.status === "active"
          ? `Confirmed project ${reviewed.code} (${reviewed.name}). It is now Active under PM ${reviewed.project_manager_name}.`
          : `Rejected project request ${reviewed.code} (${reviewed.name}).`
      );
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to review project request.");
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
      const updated = await apiRequest<Project>(
        `/api/projects/${reassignTarget.id}/pm`,
        {
          method: "PATCH",
          body: JSON.stringify({
            project_manager_id: reassignPmId,
            reason: reassignReason.trim(),
          }),
        }
      );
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

  const handleCloseProject = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!closeTarget) return;
    setBusy(true);
    setCloseError(null);
    setNotice(null);
    try {
      const closed = await apiRequest<Project>(`/api/projects/${closeTarget.id}/close`, {
        method: "POST",
        body: JSON.stringify({ reason: closeReason.trim() }),
      });
      setCloseTarget(null);
      setNotice(`Closed project ${closed.code}. Its memberships ended today.`);
      await loadData();
    } catch (err) {
      setCloseError(err instanceof ApiError ? err.detail : "Failed to close the project.");
    } finally {
      setBusy(false);
    }
  };

  const handleCancelRequest = async (project: Project) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<Project>(`/api/projects/${project.id}`, {
        method: "DELETE",
      });
      setNotice(`Cancelled pending project request ${project.code}.`);
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to cancel project request.");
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
                ? "Executive Project Governance"
                : isSectorManager
                ? `${currentUser.department_name} Sector Projects`
                : "Assigned Sector Projects"}
            </div>
            <h1 className="font-display text-2xl font-extrabold text-[#171717]">
              {isLeadership
                ? "Project Creation Approvals"
                : isSectorManager
                ? "Projects & PM Assignment"
                : "My Assigned Projects"}
            </h1>
            <p className="text-sm text-neutral-500 mt-1 max-w-2xl">
              {isLeadership
                ? "Review and confirm or reject project creation requests submitted by Sector Managers across all four client sectors."
                : isSectorManager
                ? `Create new ${currentUser.department_name} projects, assign a sector Project Manager, and submit to Leadership for confirmation.`
                : "Track projects assigned to you by your Sector Manager along with Leadership confirmation status."}
            </p>
          </div>
        </div>

        {isSectorManager && (
          <button
            type="button"
            onClick={openCreateModal}
            className="inline-flex items-center justify-center gap-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-5 py-2.5 transition-colors cursor-pointer shrink-0"
          >
            <FolderPlus className="w-4 h-4" />
            Create Project Request
          </button>
        )}
      </div>

      {/* KPI Summary Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3.5">
        <div className="bg-white rounded-2xl border border-neutral-200/90 p-4">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-neutral-500">
            Total Projects
          </div>
          <div className="font-display text-2xl font-extrabold text-[#171717] mt-1 tabular-nums">
            {projects.length}
          </div>
        </div>
        <div className="bg-white rounded-2xl border border-neutral-200/90 p-4">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-neutral-500">
            Pending Leadership
          </div>
          <div
            className={`font-display text-2xl font-extrabold mt-1 tabular-nums ${
              pendingProjects.length > 0 ? "text-[#E91D27]" : "text-[#171717]"
            }`}
          >
            {pendingProjects.length}
          </div>
        </div>
        <div className="bg-white rounded-2xl border border-neutral-200/90 p-4">
          <div className="text-[11px] font-semibold uppercase tracking-wider text-neutral-500">
            Active Projects
          </div>
          <div className="font-display text-2xl font-extrabold text-emerald-700 mt-1 tabular-nums">
            {activeProjects.length}
          </div>
        </div>
      </div>

      {/* Feedback Alerts */}
      {error && (
        <div className="rounded-xl bg-red-50 border border-red-200 px-4 py-3 text-sm text-[#E91D27] flex items-center justify-between gap-3">
          <span>{error}</span>
          <button type="button" onClick={() => setError(null)} className="cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}
      {notice && (
        <div className="rounded-xl bg-emerald-50 border border-emerald-200 px-4 py-3 text-sm text-emerald-800 flex items-center justify-between gap-3">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice(null)} className="cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* Leadership Sub-tabs + Filters */}
      <div className="bg-white rounded-2xl border border-neutral-200/90 p-4 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
        {isLeadership ? (
          <div className="inline-flex rounded-full bg-neutral-100 p-1 self-start">
            <button
              type="button"
              onClick={() => setSubTab("queue")}
              className={`px-4 py-1.5 rounded-full text-xs font-semibold transition cursor-pointer ${
                subTab === "queue"
                  ? "bg-[#171717] text-white"
                  : "text-neutral-600 hover:text-[#171717]"
              }`}
            >
              Approval Queue ({pendingProjects.length})
            </button>
            <button
              type="button"
              onClick={() => setSubTab("all")}
              className={`px-4 py-1.5 rounded-full text-xs font-semibold transition cursor-pointer ${
                subTab === "all"
                  ? "bg-[#171717] text-white"
                  : "text-neutral-600 hover:text-[#171717]"
              }`}
            >
              All Projects ({projects.length})
            </button>
          </div>
        ) : (
          <div className="text-xs font-semibold text-neutral-500">
            Showing {visibleProjects.length} project(s)
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2.5">
          <div className="relative">
            <Search className="w-4 h-4 text-neutral-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search code, name, client..."
              className="pl-9 pr-3 py-1.5 rounded-full border border-neutral-200 text-xs focus:outline-none focus:border-[#171717] w-52"
            />
          </div>

          {isLeadership && (
            <select
              value={sectorFilter}
              onChange={(e) => setSectorFilter(e.target.value)}
              className="px-3 py-1.5 rounded-full border border-neutral-200 text-xs bg-white focus:outline-none focus:border-[#171717]"
            >
              <option value="">All Sectors</option>
              {SECTOR_OPTIONS.map((s) => (
                <option key={s.code} value={s.code}>
                  {s.label}
                </option>
              ))}
            </select>
          )}

          {(!isLeadership || subTab === "all") && (
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="px-3 py-1.5 rounded-full border border-neutral-200 text-xs bg-white focus:outline-none focus:border-[#171717]"
            >
              <option value="">All Statuses</option>
              <option value="pending_approval">Pending Leadership</option>
              <option value="active">Active</option>
              <option value="rejected">Rejected</option>
              <option value="cancelled">Cancelled</option>
              <option value="closed">Closed</option>
            </select>
          )}
        </div>
      </div>

      {/* Project Cards */}
      {loading ? (
        <div className="bg-white rounded-2xl border border-neutral-200/90 p-10 text-center text-sm text-neutral-500">
          Loading projects...
        </div>
      ) : visibleProjects.length === 0 ? (
        <div className="bg-white rounded-2xl border border-neutral-200/90 p-12 text-center">
          <FolderKanban className="w-8 h-8 text-neutral-300 mx-auto mb-3" />
          <div className="font-display text-base font-bold text-[#171717]">
            {isLeadership && subTab === "queue"
              ? "No pending project approvals"
              : "No projects found"}
          </div>
          <p className="text-xs text-neutral-500 mt-1">
            {isSectorManager
              ? "Click 'Create Project Request' above to propose a new project and assign a sector Project Manager."
              : isLeadership && subTab === "queue"
              ? "All Sector Manager project requests have been reviewed."
              : "No projects match the current filter criteria."}
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4">
          {visibleProjects.map((project) => {
            const meta = STATUS_META[project.status];
            return (
              <div
                key={project.id}
                className="bg-white rounded-2xl border border-neutral-200/90 p-6 flex flex-col gap-4"
              >
                <div className="flex flex-col lg:flex-row lg:items-start lg:justify-between gap-4">
                  <div className="space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-bold px-2.5 py-0.5 rounded-md bg-neutral-100 text-[#171717]">
                        {project.code}
                      </span>
                      <span className="text-[11px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-[#E91D27]/10 text-[#E91D27]">
                        {project.department_name}
                      </span>
                      <span
                        className={`text-[11px] font-semibold px-2.5 py-0.5 rounded-full ${meta.className}`}
                      >
                        {meta.label}
                      </span>
                    </div>

                    <h3 className="font-display text-lg font-bold text-[#171717]">
                      {project.name}
                    </h3>
                    {project.client_name && (
                      <div className="text-xs font-medium text-neutral-500">
                        Client: <span className="text-neutral-700">{project.client_name}</span>
                      </div>
                    )}
                    {project.description && (
                      <p className="text-xs text-neutral-600 leading-relaxed max-w-3xl">
                        {project.description}
                      </p>
                    )}
                  </div>

                  {/* Role-Based Actions */}
                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    {isLeadership && project.status === "pending_approval" && (
                      <>
                        <button
                          type="button"
                          onClick={() => {
                            setReviewNote("");
                            setReviewModal({ project, decision: "approve" });
                          }}
                          className="inline-flex items-center gap-1.5 rounded-full bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold px-4 py-2 transition cursor-pointer"
                        >
                          <CheckCircle2 className="w-3.5 h-3.5" />
                          Confirm &amp; Approve
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setReviewNote("");
                            setReviewModal({ project, decision: "reject" });
                          }}
                          className="inline-flex items-center gap-1.5 rounded-full bg-white border border-red-200 hover:bg-red-50 text-[#E91D27] text-xs font-semibold px-4 py-2 transition cursor-pointer"
                        >
                          <XCircle className="w-3.5 h-3.5" />
                          Reject
                        </button>
                      </>
                    )}

                    {isSectorManager &&
                      (project.status === "pending_approval" || project.status === "active") && (
                        <button
                          type="button"
                          onClick={() => {
                            setReassignTarget(project);
                            setReassignPmId(project.project_manager_id);
                            setReassignReason("");
                          }}
                          className="inline-flex items-center gap-1.5 rounded-full bg-neutral-100 hover:bg-neutral-200 text-[#171717] text-xs font-semibold px-3.5 py-2 transition cursor-pointer"
                        >
                          <UserCheck className="w-3.5 h-3.5" />
                          Reassign PM
                        </button>
                      )}

                    {project.status === "active" && (
                      <button
                        type="button"
                        onClick={() => setTeamTarget(project)}
                        className="inline-flex items-center gap-1.5 rounded-full bg-neutral-100 hover:bg-neutral-200 text-[#171717] text-xs font-semibold px-3.5 py-2 transition cursor-pointer"
                      >
                        <Users className="w-3.5 h-3.5" />
                        Members &amp; Resources
                      </button>
                    )}

                    {project.status === "active" &&
                      isSectorManager &&
                      project.department_code === currentUser.department_code && (
                        <button
                          type="button"
                          onClick={() => {
                            setCloseTarget(project);
                            setCloseReason("");
                            setCloseError(null);
                          }}
                          className="inline-flex items-center gap-1.5 rounded-full bg-white border border-neutral-200 hover:border-red-300 hover:text-[#E91D27] text-neutral-600 text-xs font-semibold px-3.5 py-2 transition cursor-pointer"
                        >
                          <X className="w-3.5 h-3.5" />
                          Close project
                        </button>
                      )}

                    {isSectorManager && project.status === "pending_approval" && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleCancelRequest(project)}
                        className="inline-flex items-center gap-1.5 rounded-full bg-white border border-neutral-200 hover:border-red-300 hover:text-[#E91D27] text-neutral-600 text-xs font-semibold px-3.5 py-2 transition cursor-pointer"
                      >
                        <X className="w-3.5 h-3.5" />
                        Cancel Request
                      </button>
                    )}
                  </div>
                </div>

                {/* Metadata Grid */}
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-3 border-t border-neutral-100 text-xs">
                  <div className="flex items-start gap-2">
                    <UserCheck className="w-4 h-4 text-[#E91D27] mt-0.5 shrink-0" />
                    <div>
                      <div className="text-[11px] font-semibold text-neutral-400 uppercase">
                        Assigned PM
                      </div>
                      <div className="font-semibold text-[#171717]">
                        {project.project_manager_name}
                      </div>
                      <div className="text-[11px] text-neutral-500">
                        {project.project_manager_email}
                      </div>
                    </div>
                  </div>

                  <div className="flex items-start gap-2">
                    <Briefcase className="w-4 h-4 text-neutral-400 mt-0.5 shrink-0" />
                    <div>
                      <div className="text-[11px] font-semibold text-neutral-400 uppercase">
                        Requested By
                      </div>
                      <div className="font-semibold text-[#171717]">
                        {project.created_by_name}
                      </div>
                      <div className="text-[11px] text-neutral-500">
                        {project.department_name} Manager
                      </div>
                    </div>
                  </div>

                  <div className="flex items-start gap-2">
                    <Calendar className="w-4 h-4 text-neutral-400 mt-0.5 shrink-0" />
                    <div>
                      <div className="text-[11px] font-semibold text-neutral-400 uppercase">
                        Timeline
                      </div>
                      <div className="font-semibold text-[#171717]">
                        {project.start_date || "TBD"} &rarr; {project.end_date || "TBD"}
                      </div>
                    </div>
                  </div>
                </div>

                {/* Justification & Leadership Decision */}
                <div className="rounded-xl bg-[#F7F7F8] border border-neutral-200/70 px-4 py-3 text-xs space-y-1.5">
                  <div>
                    <span className="font-semibold text-[#171717]">Manager Justification: </span>
                    <span className="text-neutral-600">{project.justification}</span>
                  </div>
                  {project.reviewed_by_name && (
                    <div>
                      <span className="font-semibold text-[#171717]">
                        Leadership Decision ({project.reviewed_by_name}):{" "}
                      </span>
                      <span className="text-neutral-600">{project.review_note}</span>
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Modal: Create Project Request (Sector Manager) */}
      {showCreateModal && (
        <div className="fixed inset-0 z-50 bg-black/40 backdrop-blur-xs flex items-center justify-center p-4">
<div
            role="dialog"
            aria-modal="true"
            aria-labelledby="create-project-title"
            onKeyDown={(e) => e.key === "Escape" && setShowCreateModal(false)}
            className="bg-white rounded-2xl border border-neutral-200 max-w-xl w-full p-6 max-h-[90vh] overflow-y-auto shadow-xl"
          >
            <div className="flex items-center justify-between mb-4">
              <div>
                <h2 id="create-project-title" className="font-display text-lg font-bold text-[#171717]">
                  Create Project Request ({currentUser.department_name})
                </h2>
                <p className="text-xs text-neutral-500 mt-0.5">
                  Assign a Project Manager from your sector and send to Leadership for confirmation.
                </p>
              </div>
              <button
                type="button"
                aria-label="Close"
                autoFocus={sectorPms.length === 0}
                onClick={() => setShowCreateModal(false)}
                className="p-1.5 rounded-full hover:bg-neutral-100 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            {sectorPms.length === 0 ? (
              <div className="rounded-xl bg-amber-50 border border-amber-200 p-4 text-xs text-amber-800">
                No active Project Managers are currently provisioned in {currentUser.department_name}.
                Ask HR &amp; IT to onboard a Project Manager for your sector first.
              </div>
            ) : (
              <form onSubmit={handleCreateProject} className="space-y-4">
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  <div>
                    <label className="block text-xs font-semibold text-neutral-700 mb-1">
                      Project Code *
                    </label>
                    <input
                      type="text"
                      required
                      autoFocus
                      minLength={2}
                      maxLength={32}
                      placeholder="e.g. TECH-NOVA"
                      value={createForm.code}
                      onChange={(e) =>
                        setCreateForm({ ...createForm, code: e.target.value.toUpperCase() })
                      }
                      className="w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs font-mono focus:outline-none focus:border-[#171717]"
                    />
                  </div>
                  <div className="sm:col-span-2">
                    <label className="block text-xs font-semibold text-neutral-700 mb-1">
                      Project Name *
                    </label>
                    <input
                      type="text"
                      required
                      minLength={3}
                      maxLength={160}
                      placeholder="e.g. Nova Analytics Platform"
                      value={createForm.name}
                      onChange={(e) => setCreateForm({ ...createForm, name: e.target.value })}
                      className="w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs focus:outline-none focus:border-[#171717]"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs font-semibold text-neutral-700 mb-1">
                      Assign Sector Project Manager *
                    </label>
                    <select
                      required
                      value={createForm.project_manager_id}
                      onChange={(e) =>
                        setCreateForm({ ...createForm, project_manager_id: e.target.value })
                      }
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
                      Client Name
                    </label>
                    <input
                      type="text"
                      maxLength={160}
                      placeholder="e.g. Acme Global"
                      value={createForm.client_name}
                      onChange={(e) =>
                        setCreateForm({ ...createForm, client_name: e.target.value })
                      }
                      className="w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs focus:outline-none focus:border-[#171717]"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs font-semibold text-neutral-700 mb-1">
                      Start Date
                    </label>
                    <input
                      type="date"
                      value={createForm.start_date}
                      onChange={(e) =>
                        setCreateForm({ ...createForm, start_date: e.target.value })
                      }
                      className="w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs focus:outline-none focus:border-[#171717]"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-neutral-700 mb-1">
                      Target End Date
                    </label>
                    <input
                      type="date"
                      value={createForm.end_date}
                      onChange={(e) => setCreateForm({ ...createForm, end_date: e.target.value })}
                      className="w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs focus:outline-none focus:border-[#171717]"
                    />
                  </div>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-neutral-700 mb-1">
                    Project Scope &amp; Deliverables
                  </label>
                  <textarea
                    rows={2}
                    maxLength={2000}
                    placeholder="Key milestones, architecture deliverables, or campaign goals..."
                    value={createForm.description}
                    onChange={(e) => setCreateForm({ ...createForm, description: e.target.value })}
                    className="w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs focus:outline-none focus:border-[#171717]"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-neutral-700 mb-1">
                    Business Justification for Leadership Approval *
                  </label>
                  <textarea
                    rows={2}
                    required
                    minLength={3}
                    maxLength={500}
                    placeholder="Why should Leadership confirm this project and allocate the assigned PM?"
                    value={createForm.justification}
                    onChange={(e) =>
                      setCreateForm({ ...createForm, justification: e.target.value })
                    }
                    className="w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs focus:outline-none focus:border-[#171717]"
                  />
                </div>

                <div className="flex items-center justify-end gap-2 pt-2">
                  <button
                    type="button"
                    onClick={() => setShowCreateModal(false)}
                    className="rounded-full border border-neutral-200 px-4 py-2 text-xs font-semibold text-neutral-600 hover:bg-neutral-50 cursor-pointer"
                  >
                    Cancel
                  </button>
                  <button
                    type="submit"
                    disabled={busy}
                    className="inline-flex items-center gap-1.5 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-5 py-2 transition cursor-pointer disabled:opacity-50"
                  >
                    <Send className="w-3.5 h-3.5" />
                    {busy ? "Submitting..." : "Send to Leadership"}
                  </button>
                </div>
              </form>
            )}
          </div>
        </div>
      )}

      {/* Modal: Leadership Review (Confirm / Reject) */}
      {reviewModal && (
        <div className="fixed inset-0 z-50 bg-black/40 backdrop-blur-xs flex items-center justify-center p-4">
<div
            role="dialog"
            aria-modal="true"
            aria-labelledby="review-project-title"
            onKeyDown={(e) => e.key === "Escape" && setReviewModal(null)}
            className="bg-white rounded-2xl border border-neutral-200 max-w-md w-full p-6 shadow-xl"
          >
            <div className="flex items-center justify-between mb-3">
              <h2 id="review-project-title" className="font-display text-lg font-bold text-[#171717]">
                {reviewModal.decision === "approve"
                  ? "Confirm Project Creation"
                  : "Reject Project Request"}
              </h2>
              <button
                type="button"
                aria-label="Close"
                onClick={() => setReviewModal(null)}
                className="p-1.5 rounded-full hover:bg-neutral-100 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="rounded-xl bg-[#F7F7F8] border border-neutral-200 p-3.5 text-xs space-y-1 mb-4">
              <div className="font-bold text-[#171717]">
                {reviewModal.project.code} &mdash; {reviewModal.project.name}
              </div>
              <div className="text-neutral-600">
                Sector: {reviewModal.project.department_name} &bull; PM:{" "}
                {reviewModal.project.project_manager_name}
              </div>
            </div>

            <form onSubmit={handleReviewSubmit} className="space-y-4">
              <div>
                <label className="block text-xs font-semibold text-neutral-700 mb-1">
                  Leadership Note {reviewModal.decision === "reject" ? "*" : "(optional)"}
                </label>
                <textarea
                  rows={3}
                  autoFocus
                  required={reviewModal.decision === "reject"}
                  minLength={reviewModal.decision === "reject" ? 3 : 0}
                  maxLength={500}
                  placeholder={
                    reviewModal.decision === "approve"
                      ? "Optional confirmation note for the Sector Manager & PM..."
                      : "Explain why this project creation request is being rejected..."
                  }
                  value={reviewNote}
                  onChange={(e) => setReviewNote(e.target.value)}
                  className="w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs focus:outline-none focus:border-[#171717]"
                />
              </div>

              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setReviewModal(null)}
                  className="rounded-full border border-neutral-200 px-4 py-2 text-xs font-semibold text-neutral-600 hover:bg-neutral-50 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className={`rounded-full text-white text-xs font-semibold px-5 py-2 transition cursor-pointer disabled:opacity-50 ${
                    reviewModal.decision === "approve"
                      ? "bg-emerald-600 hover:bg-emerald-700"
                      : "bg-[#E91D27] hover:bg-red-700"
                  }`}
                >
                  {busy
                    ? "Saving..."
                    : reviewModal.decision === "approve"
                    ? "Confirm & Activate"
                    : "Reject Request"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Modal: Reassign Sector PM */}
      {reassignTarget && (
        <div className="fixed inset-0 z-50 bg-black/40 backdrop-blur-xs flex items-center justify-center p-4">
<div
            role="dialog"
            aria-modal="true"
            aria-labelledby="reassign-pm-title"
            onKeyDown={(e) => e.key === "Escape" && setReassignTarget(null)}
            className="bg-white rounded-2xl border border-neutral-200 max-w-md w-full p-6 shadow-xl"
          >
            <div className="flex items-center justify-between mb-3">
              <h2 id="reassign-pm-title" className="font-display text-lg font-bold text-[#171717]">
                Reassign Project Manager
              </h2>
              <button
                type="button"
                aria-label="Close"
                onClick={() => setReassignTarget(null)}
                className="p-1.5 rounded-full hover:bg-neutral-100 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-xs text-neutral-500 mb-4">
              Select another active Project Manager in {reassignTarget.department_name} for{" "}
              <span className="font-semibold text-[#171717]">{reassignTarget.code}</span>.
            </p>
            <form onSubmit={handleReassignPm} className="space-y-4">
              <div>
                <label className="block text-xs font-semibold text-neutral-700 mb-1">
                  Project Manager *
                </label>
                <select
                  required
                  autoFocus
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
                  placeholder="e.g. Balancing Q1 delivery capacity"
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

      {/* Modal: Close an active project (US21) */}
      {closeTarget && (
        <div className="fixed inset-0 z-50 bg-black/40 backdrop-blur-xs flex items-center justify-center p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="close-project-title"
            onKeyDown={(e) => e.key === "Escape" && setCloseTarget(null)}
            className="bg-white rounded-2xl border border-neutral-200 max-w-md w-full p-6 shadow-xl"
          >
            <div className="flex items-center justify-between mb-3">
              <h2 id="close-project-title" className="font-display text-lg font-bold text-[#171717]">
                Close project {closeTarget.code}
              </h2>
              <button
                type="button"
                aria-label="Close"
                onClick={() => setCloseTarget(null)}
                className="p-1.5 rounded-full hover:bg-neutral-100 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            <p className="text-xs text-neutral-500 mb-4">
              Every membership of {closeTarget.name} ends today.
            </p>
            {closeError && (
              <div role="alert" className="rounded-xl bg-red-50 border border-red-200 p-3 text-xs text-[#E91D27] mb-4">
                {closeError}
              </div>
            )}
            <form onSubmit={handleCloseProject} className="space-y-4">
              <label className="block text-xs font-semibold text-neutral-700">
                Reason (required)
                <textarea
                  rows={3}
                  autoFocus
                  required
                  minLength={3}
                  maxLength={500}
                  value={closeReason}
                  onChange={(e) => setCloseReason(e.target.value)}
                  className="w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs font-normal mt-1 focus:outline-none focus:border-[#171717]"
                />
              </label>
              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setCloseTarget(null)}
                  className="rounded-full border border-neutral-200 px-4 py-2 text-xs font-semibold text-neutral-600 hover:bg-neutral-50 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="rounded-full bg-[#E91D27] hover:bg-red-700 text-white text-xs font-semibold px-5 py-2 transition cursor-pointer disabled:opacity-50"
                >
                  {busy ? "Saving..." : "Close project"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {teamTarget && (
        <ProjectTeamModal
          project={teamTarget}
          canManageMembers={isSectorManager && teamTarget.department_code === currentUser.department_code}
          canManageResources={teamTarget.project_manager_id === currentUser.id}
          onClose={() => setTeamTarget(null)}
        />
      )}
    </div>
  );
};

const ProjectTeamModal: React.FC<{
  project: Project;
  canManageMembers: boolean;
  canManageResources: boolean;
  onClose: () => void;
}> = ({ project, canManageMembers, canManageResources, onClose }) => {
  const [members, setMembers] = useState<ProjectMembership[]>([]);
  const [resources, setResources] = useState<ProjectResource[]>([]);
  const [sectorStaff, setSectorStaff] = useState<User[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [newMemberId, setNewMemberId] = useState("");
  const [newKind, setNewKind] = useState<ResourceKind>("jira_project");
  const [newRef, setNewRef] = useState("");
  const [accessRequests, setAccessRequests] = useState<AccessRequest[]>([]);
  const [reqUserId, setReqUserId] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [reqReason, setReqReason] = useState("");

  const base = `/api/projects/${project.id}`;

  const load = useCallback(async () => {
    setError(null);
    try {
      const [memberList, resourceList, staff, requestList] = await Promise.all([
        apiRequest<ProjectMembership[]>(`${base}/members`),
        apiRequest<ProjectResource[]>(`${base}/resources`),
        canManageMembers
          ? apiRequest<User[]>(`/api/users?department_code=${project.department_code}&is_active=true`)
          : Promise.resolve([]),
        canManageResources
          ? apiRequest<AccessRequest[]>(`${base}/access-requests`)
          : Promise.resolve([]),
      ]);
      setMembers(memberList);
      setResources(resourceList);
      setSectorStaff(staff.filter((u) => u.role !== "manager"));
      setAccessRequests(requestList);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to load members and resources.");
    }
  }, [base, canManageMembers, canManageResources, project.department_code]);

  useEffect(() => {
    void load();
  }, [load]);

  const run = async (path: string, init: RequestInit) => {
    setBusy(true);
    setError(null);
    try {
      await apiRequest<unknown>(path, init);
      await load();
      return true;
    } catch (err) {
      // Refused: the list was out of date. load clears the error, so set it after.
      if (err instanceof ApiError && (err.status === 403 || err.status === 409)) await load();
      setError(err instanceof ApiError ? err.detail : "Request failed.");
      return false;
    } finally {
      setBusy(false);
    }
  };

  const activeMemberIds = new Set(members.filter((m) => m.status === "active").map((m) => m.user_id));
  const candidates = sectorStaff.filter((u) => !activeMemberIds.has(u.id));

  const handleAddMember = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newMemberId) return;
    if (await run(`${base}/members`, { method: "POST", body: JSON.stringify({ user_id: newMemberId }) })) {
      setNewMemberId("");
    }
  };

  const handleRegister = async (e: React.FormEvent) => {
    e.preventDefault();
    if (
      await run(`${base}/resources`, {
        method: "POST",
        body: JSON.stringify({ kind: newKind, ref: newRef.trim() }),
      })
    ) {
      setNewRef("");
    }
  };

  // The same rule as the server: only a pending grant, or an approved one that has not ended, blocks a new request.
  // A cancelled request changed nothing.
  const accessState = (resourceId: string) => {
    const rows = accessRequests
      .filter((r) => r.target_user_id === reqUserId && r.resource_id === resourceId && r.status !== "cancelled")
      .sort((x, y) => y.created_at.localeCompare(x.created_at));
    if (rows.some((r) => r.type === "grant" && r.status === "pending")) return "pending";
    const last = rows.filter((r) => r.status === "approved").sort((x, y) => (y.reviewed_at ?? "").localeCompare(x.reviewed_at ?? ""))[0];
    const granted = last?.type === "grant";
    const expired = granted && !!last.expires_at && last.expires_at < todayInColombo();
    if (granted && !expired) return rows.some((r) => r.status === "pending") ? "revoking" : "approved";
    if (rows.find((r) => r.type === "grant")?.status === "rejected") return "rejected";
    return expired ? "expired" : "none";
  };
  const BADGES = {
    none: "no access",
    pending: "pending",
    revoking: "waiting for IT to revoke",
    expired: "expired \u2014 request again",
    approved: "approved",
    rejected: "rejected \u2014 request again",
  } as const;

  const handleRequestAccess = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const failures: string[] = [];
    for (const id of picked) {
      try {
        await apiRequest<unknown>(`${base}/access-requests`, {
          method: "POST",
          body: JSON.stringify({ resource_id: id, target_user_id: reqUserId, reason: reqReason.trim() }),
        });
      } catch (err) {
        const ref = resources.find((r) => r.id === id)?.ref ?? id;
        failures.push(`${ref}: ${err instanceof ApiError ? err.detail : "Request failed."}`);
      }
    }
    setPicked([]);
    setReqReason("");
    await load();
    if (failures.length) setError(failures.join("; "));
    setBusy(false);
  };

  const selectClass =
    "w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs bg-white focus:outline-none focus:border-[#171717]";

  return (
    <div className="fixed inset-0 z-50 bg-black/40 backdrop-blur-xs flex items-center justify-center p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="project-team-title"
        onKeyDown={(e) => e.key === "Escape" && onClose()}
        className="bg-white rounded-2xl border border-neutral-200 max-w-xl w-full p-6 max-h-[90vh] overflow-y-auto shadow-xl"
      >
        <div className="flex items-center justify-between mb-4">
          <div>
            <h2 id="project-team-title" className="font-display text-lg font-bold text-[#171717]">Members &amp; Resources</h2>
            <p className="text-xs text-neutral-500 mt-0.5">
              {project.code} &mdash; {project.name}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            autoFocus
            className="p-1.5 rounded-full hover:bg-neutral-100 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {error && (
          <div className="rounded-xl bg-red-50 border border-red-200 p-3 text-xs text-[#E91D27] mb-4">
            {error}
          </div>
        )}

        <section className="space-y-2 mb-6">
          <h3 className="text-xs font-semibold text-neutral-700 uppercase">Members</h3>
          {members.length === 0 ? (
            <p className="text-xs text-neutral-500">No members yet.</p>
          ) : (
            <ul className="divide-y divide-neutral-100 rounded-xl border border-neutral-200">
              {members.map((m) => (
                <li key={m.id} className="flex items-center justify-between gap-2 px-3 py-2 text-xs">
                  <div>
                    <div className="font-semibold text-[#171717]">{m.user_name}</div>
                    <div className="text-neutral-500">
                      {m.start_date}
                      {m.end_date ? ` to ${m.end_date}` : " onwards"} &bull; {m.status}
                    </div>
                  </div>
                  {canManageMembers && m.status === "active" && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void run(`${base}/members/${m.id}`, { method: "DELETE" })}
                      className="rounded-full border border-neutral-200 hover:border-red-300 hover:text-[#E91D27] text-neutral-600 font-semibold px-3 py-1 cursor-pointer disabled:opacity-50"
                    >
                      Remove
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
          {canManageMembers && (
            <form onSubmit={handleAddMember} className="flex gap-2 pt-1">
              <select
                required
                aria-label="Employee to add"
                value={newMemberId}
                onChange={(e) => setNewMemberId(e.target.value)}
                className="flex-1 rounded-xl border border-neutral-200 px-3 py-2 text-xs bg-white focus:outline-none focus:border-[#171717]"
              >
                <option value="">Select a {project.department_name} employee...</option>
                {candidates.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.full_name} ({u.email})
                  </option>
                ))}
              </select>
              <button
                type="submit"
                disabled={busy || !newMemberId}
                className="rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-4 py-2 transition cursor-pointer disabled:opacity-50"
              >
                Add
              </button>
            </form>
          )}
        </section>

        <section className="space-y-2">
          <h3 className="text-xs font-semibold text-neutral-700 uppercase">Resources</h3>
          {resources.length === 0 ? (
            <p className="text-xs text-neutral-500">No resources registered.</p>
          ) : (
            <ul className="divide-y divide-neutral-100 rounded-xl border border-neutral-200">
              {resources.map((r) => (
                <li key={r.id} className="flex items-center justify-between gap-2 px-3 py-2 text-xs">
                  <div>
                    <div className="font-mono font-semibold text-[#171717]">{r.ref}</div>
                    <div className="text-neutral-500">
                      {RESOURCE_KIND_LABELS[r.kind]} &bull; {r.status}
                    </div>
                  </div>
                  {canManageResources && r.status === "active" && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void run(`${base}/resources/${r.id}/retire`, { method: "POST" })}
                      className="rounded-full border border-neutral-200 hover:border-red-300 hover:text-[#E91D27] text-neutral-600 font-semibold px-3 py-1 cursor-pointer disabled:opacity-50"
                    >
                      Retire
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
          {canManageResources && (
            <form onSubmit={handleRegister} className="flex gap-2 pt-1">
              <select
                aria-label="Resource kind"
                value={newKind}
                onChange={(e) => setNewKind(e.target.value as ResourceKind)}
                className="rounded-xl border border-neutral-200 px-3 py-2 text-xs bg-white focus:outline-none focus:border-[#171717]"
              >
                {(Object.keys(RESOURCE_KIND_LABELS) as ResourceKind[]).map((k) => (
                  <option key={k} value={k}>
                    {RESOURCE_KIND_LABELS[k]}
                  </option>
                ))}
              </select>
              <input
                type="text"
                required
                maxLength={255}
                aria-label="Resource reference"
                placeholder={newKind === "github_repo" ? "owner/name" : newKind === "jira_project" ? "e.g. NOVA" : "Reference"}
                value={newRef}
                onChange={(e) => setNewRef(e.target.value)}
                className="flex-1 rounded-xl border border-neutral-200 px-3 py-2 text-xs font-mono focus:outline-none focus:border-[#171717]"
              />
              <button
                type="submit"
                disabled={busy}
                className="rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-4 py-2 transition cursor-pointer disabled:opacity-50"
              >
                Register
              </button>
            </form>
          )}
        </section>

        {canManageResources && (
          <section className="space-y-2 mt-6">
            <h3 className="text-xs font-semibold text-neutral-700 uppercase">Access requests</h3>
            <form onSubmit={handleRequestAccess} className="grid grid-cols-2 gap-2">
              <label className="text-xs font-semibold text-neutral-700">
                Member
                <select
                  required
                  value={reqUserId}
                  onChange={(e) => {
                    setReqUserId(e.target.value);
                    setPicked([]);
                  }}
                  className={`${selectClass} mt-1 font-normal`}
                >
                  <option value="">Select a member...</option>
                  {members
                    .filter((m) => m.status === "active")
                    .map((m) => (
                      <option key={m.id} value={m.user_id}>
                        {m.user_name}
                      </option>
                    ))}
                </select>
              </label>
              <fieldset className="col-span-2">
                <legend className="text-xs font-semibold text-neutral-700">Resources</legend>
                {!reqUserId ? (
                  <p className="text-xs text-neutral-500 mt-1">Select a member to see their access.</p>
                ) : (
                  <ul className="mt-1 divide-y divide-neutral-100 rounded-xl border border-neutral-200">
                    {resources
                      .filter((r) => r.status === "active")
                      .map((r) => {
                        const st = accessState(r.id);
                        const locked = st === "pending" || st === "revoking" || st === "approved";
                        return (
                          <li key={r.id}>
                            <label className="flex items-center gap-2 px-3 py-2 text-xs">
                              <input
                                type="checkbox"
                                disabled={locked || busy}
                                checked={picked.includes(r.id)}
                                onChange={(e) =>
                                  setPicked((p) => (e.target.checked ? [...p, r.id] : p.filter((x) => x !== r.id)))
                                }
                              />
                              <span className="text-neutral-500">{RESOURCE_KIND_LABELS[r.kind]}</span>
                              <span className="font-mono font-semibold text-[#171717]">{r.ref}</span>
                              <span className="ml-auto rounded-full border border-neutral-200 px-2 py-0.5 text-neutral-600">
                                {BADGES[st]}
                              </span>
                            </label>
                          </li>
                        );
                      })}
                  </ul>
                )}
              </fieldset>
              <label className="col-span-2 text-xs font-semibold text-neutral-700">
                Reason (optional)
                <input
                  type="text"
                  maxLength={500}
                  value={reqReason}
                  onChange={(e) => setReqReason(e.target.value)}
                  className={`${selectClass} mt-1 font-normal`}
                />
              </label>
              <div className="col-span-2 flex justify-end">
                <button
                  type="submit"
                  disabled={busy || picked.length === 0}
                  className="rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-4 py-2 transition cursor-pointer disabled:opacity-50"
                >
                  Request access ({picked.length})
                </button>
              </div>
            </form>
            {accessRequests.length === 0 ? (
              <p className="text-xs text-neutral-500">No access requests yet.</p>
            ) : (
              <ul className="divide-y divide-neutral-100 rounded-xl border border-neutral-200">
                {accessRequests.map((r) => (
                  <li key={r.id} className="px-3 py-2 text-xs">
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-semibold text-[#171717]">
                        <AccessTypeBadge type={r.type} /> {r.target_user_name} &rarr;{" "}
                        <span className="font-mono">{r.resource_ref}</span>
                      </span>
                      <span className="text-neutral-600">{r.status}</span>
                    </div>
                    {r.type === "revoke" && <div className="text-neutral-600 mt-0.5">{r.reason}.</div>}
                    {r.status === "cancelled" && r.review_note && (
                      <div className="text-neutral-600 mt-0.5">Cancelled: {r.review_note}.</div>
                    )}
                    {r.status === "rejected" && r.review_note && (
                      <div className="text-[#E91D27] mt-0.5">Reason: {r.review_note}</div>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
        )}
      </div>
    </div>
  );
};
