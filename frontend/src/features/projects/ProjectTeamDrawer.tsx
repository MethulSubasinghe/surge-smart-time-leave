import React, { useCallback, useEffect, useState } from "react";
import {
  CheckCircle2,
  KeyRound,
  Send,
  ShieldAlert,
  Trash2,
  UserPlus,
  Users,
  X,
} from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import {
  EMPLOYMENT_DEFAULTS,
  type OrgConnectionPublicStatus,
  type Project,
  type ProjectMember,
  type ResourceAccessLevel,
  type ResourceAccessRequest,
  type SectorEmployeeOption,
  type WorktoolProvider,
} from "../../shared/types";
import { useAuth } from "../auth/AuthContext";

interface ProjectTeamDrawerProps {
  project: Project;
  onClose: () => void;
  onChanged: () => void;
}

export const ProjectTeamDrawer: React.FC<ProjectTeamDrawerProps> = ({
  project,
  onClose,
  onChanged,
}) => {
  const { user } = useAuth();
  const [members, setMembers] = useState<ProjectMember[]>([]);
  const [sectorEmployees, setSectorEmployees] = useState<SectorEmployeeOption[]>([]);
  const [accessRequests, setAccessRequests] = useState<ResourceAccessRequest[]>([]);
  const [worktoolStatuses, setWorktoolStatuses] = useState<OrgConnectionPublicStatus[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Manager assign employee form
  const [assignUserId, setAssignUserId] = useState("");
  const [assignRole, setAssignRole] = useState("Contributor");

  // PM request resource access form
  const [reqTargetId, setReqTargetId] = useState("");
  const [reqProvider, setReqProvider] = useState<WorktoolProvider>("jira");
  const [reqResource, setReqResource] = useState(project.code);
  const [reqLevel, setReqLevel] = useState<ResourceAccessLevel>("write");
  const [reqExtUser, setReqExtUser] = useState("");
  const [reqJustification, setReqJustification] = useState("");

  const isSectorManager = Boolean(
    user?.capabilities.can_import_jira_projects && user.department_code === project.department_code
  );
  const isAssignedPm = Boolean(
    user?.capabilities.is_project_manager && user.id === project.project_manager_id
  );

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [memberList, reqList, toolList, staffList] = await Promise.all([
        apiRequest<ProjectMember[]>(`/api/projects/${project.id}/members`),
        apiRequest<ResourceAccessRequest[]>(
          `/api/projects/resource-requests?project_id=${project.id}`
        ),
        apiRequest<OrgConnectionPublicStatus[]>("/api/integrations/org/status"),
        isSectorManager
          ? apiRequest<SectorEmployeeOption[]>("/api/projects/sector-employees")
          : Promise.resolve([]),
      ]);
      setMembers(memberList);
      setAccessRequests(reqList);
      setWorktoolStatuses(toolList);
      setSectorEmployees(staffList);

      const assignedIds = new Set(memberList.map((m) => m.user_id));
      const availableStaff = staffList.filter((s) => !assignedIds.has(s.id));
      setAssignUserId((prev) =>
        availableStaff.some((s) => s.id === prev) ? prev : availableStaff[0]?.id || ""
      );
      setReqTargetId((prev) =>
        memberList.some((m) => m.user_id === prev) ? prev : memberList[0]?.user_id || ""
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to load project staffing.");
    } finally {
      setLoading(false);
    }
  }, [project.id, isSectorManager]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const assignedIds = new Set(members.map((m) => m.user_id));
  const unassignedSectorStaff = sectorEmployees.filter((s) => !assignedIds.has(s.id));
  const selectedToolStatus = worktoolStatuses.find((w) => w.provider === reqProvider);

  const handleAssignMember = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!assignUserId) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<ProjectMember>(`/api/projects/${project.id}/members`, {
        method: "POST",
        body: JSON.stringify({
          user_id: assignUserId,
          role_on_project: assignRole.trim() || "Contributor",
        }),
      });
      setAssignRole("Contributor");
      setNotice("Assigned employee to project team.");
      await loadAll();
      onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to assign employee.");
    } finally {
      setBusy(false);
    }
  };

  const handleRemoveMember = async (member: ProjectMember) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest(`/api/projects/${project.id}/members/${member.id}`, {
        method: "DELETE",
      });
      setNotice(`Removed ${member.user_name} from ${project.code}.`);
      await loadAll();
      onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to remove member.");
    } finally {
      setBusy(false);
    }
  };

  const handleRequestAccess = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!reqTargetId) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<ResourceAccessRequest>(`/api/projects/${project.id}/resource-requests`, {
        method: "POST",
        body: JSON.stringify({
          target_user_id: reqTargetId,
          provider: reqProvider,
          resource_identifier: reqResource.trim(),
          access_level: reqLevel,
          external_username: reqExtUser.trim(),
          justification: reqJustification.trim(),
        }),
      });
      setReqResource("");
      setReqExtUser("");
      setReqJustification("");
      setNotice("Resource access request sent to IT for approval & provisioning.");
      await loadAll();
      onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to submit resource access request.");
    } finally {
      setBusy(false);
    }
  };

  const handleCancelAccess = async (req: ResourceAccessRequest) => {
    setBusy(true);
    setError(null);
    try {
      await apiRequest(`/api/projects/resource-requests/${req.id}`, { method: "DELETE" });
      setNotice("Cancelled pending resource access request.");
      await loadAll();
      onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to cancel request.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-end">
      <div className="bg-[#F7F7F8] w-full max-w-2xl h-full overflow-y-auto shadow-2xl border-l border-neutral-200 flex flex-col">
        {/* Drawer Header */}
        <div className="sticky top-0 z-10 bg-white border-b border-neutral-200 px-6 py-4 flex items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2">
              <span className="font-mono text-xs font-bold px-2 py-0.5 rounded bg-neutral-100 text-[#171717]">
                {project.code}
              </span>
              <span className="text-[11px] font-bold uppercase tracking-wider text-[#E91D27]">
                {project.department_name}
              </span>
            </div>
            <h2 className="font-display text-lg font-extrabold text-[#171717] mt-0.5">
              {project.name} &mdash; Team &amp; Resource Access
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-2 rounded-full text-neutral-400 hover:text-[#171717] hover:bg-neutral-100 cursor-pointer"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="p-6 space-y-6 flex-1">
          {error && (
            <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-700 flex items-center gap-2">
              <ShieldAlert className="w-4 h-4 shrink-0" />
              {error}
            </div>
          )}
          {notice && (
            <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs text-emerald-800 flex items-center gap-2">
              <CheckCircle2 className="w-4 h-4 shrink-0" />
              {notice}
            </div>
          )}

          {/* ==================== SECTION 1: ASSIGNED PROJECT TEAM ==================== */}
          <div className="bg-white rounded-2xl border border-neutral-200/90 p-5 space-y-4">
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2">
                <Users className="w-4 h-4 text-[#E91D27]" />
                <h3 className="font-display text-sm font-bold text-[#171717]">
                  Assigned Project Team ({members.length})
                </h3>
              </div>
              <span className="text-[11px] text-neutral-500">
                PM: <strong className="text-[#171717]">{project.project_manager_name}</strong>
              </span>
            </div>

            {isSectorManager && (
              <form
                onSubmit={handleAssignMember}
                className="grid grid-cols-1 sm:grid-cols-12 gap-2.5 bg-[#FAFAFB] border border-neutral-200/80 rounded-xl p-3"
              >
                <div className="sm:col-span-5">
                  <select
                    required
                    value={assignUserId}
                    onChange={(e) => setAssignUserId(e.target.value)}
                    className="w-full px-3 py-2 rounded-lg border border-neutral-200 bg-white text-xs"
                  >
                    {unassignedSectorStaff.length === 0 ? (
                      <option value="">All {project.department_name} staff assigned</option>
                    ) : (
                      unassignedSectorStaff.map((emp) => (
                        <option key={emp.id} value={emp.id}>
                          {emp.full_name} ({EMPLOYMENT_DEFAULTS[emp.employment_type].label})
                        </option>
                      ))
                    )}
                  </select>
                </div>
                <div className="sm:col-span-4">
                  <input
                    required
                    value={assignRole}
                    onChange={(e) => setAssignRole(e.target.value)}
                    placeholder="Role on project"
                    className="w-full px-3 py-2 rounded-lg border border-neutral-200 bg-white text-xs"
                  />
                </div>
                <div className="sm:col-span-3">
                  <button
                    type="submit"
                    disabled={busy || !assignUserId}
                    className="w-full inline-flex items-center justify-center gap-1 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold py-2 px-3 transition cursor-pointer disabled:opacity-50"
                  >
                    <UserPlus className="w-3.5 h-3.5" />
                    Assign
                  </button>
                </div>
              </form>
            )}

            {loading ? (
              <p className="text-xs text-neutral-400">Loading project members...</p>
            ) : members.length === 0 ? (
              <p className="text-xs text-neutral-400">
                No employees assigned yet. The {project.department_name} Manager can assign team members here.
              </p>
            ) : (
              <div className="divide-y divide-neutral-100">
                {members.map((m) => (
                  <div key={m.id} className="py-2.5 flex items-center justify-between gap-3">
                    <div>
                      <div className="text-sm font-semibold text-[#171717]">{m.user_name}</div>
                      <div className="text-xs text-neutral-500">
                        {m.role_on_project} &bull; {m.user_email} &bull;{" "}
                        {EMPLOYMENT_DEFAULTS[m.employment_type].label} ({m.weekly_capacity_hours}h)
                      </div>
                    </div>
                    {isSectorManager && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void handleRemoveMember(m)}
                        className="p-1.5 rounded-lg text-neutral-400 hover:text-red-600 hover:bg-red-50 transition cursor-pointer"
                        title="Remove from project"
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* ==================== SECTION 2: PROJECT RESOURCE ACCESS (PM -> IT) ==================== */}
          <div className="bg-white rounded-2xl border border-neutral-200/90 p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <KeyRound className="w-4 h-4 text-[#E91D27]" />
                <h3 className="font-display text-sm font-bold text-[#171717]">
                  Project Resource Access (PM &rarr; IT)
                </h3>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {worktoolStatuses.map((wt) => (
                  <span
                    key={wt.provider}
                    className={`text-[10px] font-bold uppercase px-2 py-0.5 rounded-full ${
                      wt.status === "connected"
                        ? "bg-emerald-50 text-emerald-700"
                        : "bg-neutral-100 text-neutral-400"
                    }`}
                  >
                    {wt.provider.replace("_", " ")}: {wt.status}
                  </span>
                ))}
              </div>
            </div>

            {isAssignedPm && (
              <form
                onSubmit={handleRequestAccess}
                className="bg-[#FAFAFB] border border-neutral-200/80 rounded-xl p-4 space-y-3"
              >
                <div className="text-xs font-semibold text-[#171717]">
                  Request Worktool Resource Access for Assigned Employee
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  <div>
                    <label className="block text-[11px] font-semibold text-neutral-500 mb-1">
                      Assigned Employee
                    </label>
                    <select
                      required
                      value={reqTargetId}
                      onChange={(e) => setReqTargetId(e.target.value)}
                      className="w-full px-3 py-2 rounded-lg border border-neutral-200 bg-white text-xs"
                    >
                      {members.length === 0 ? (
                        <option value="">Wait for Sector Manager to assign employees</option>
                      ) : (
                        members.map((m) => (
                          <option key={m.user_id} value={m.user_id}>
                            {m.user_name} ({m.role_on_project})
                          </option>
                        ))
                      )}
                    </select>
                  </div>

                  <div>
                    <label className="block text-[11px] font-semibold text-neutral-500 mb-1">
                      Company Worktool
                    </label>
                    <select
                      value={reqProvider}
                      onChange={(e) => {
                        const next = e.target.value as WorktoolProvider;
                        setReqProvider(next);
                        if (next === "jira") setReqResource(project.code);
                        else if (next === "github") setReqResource(project.github_repo || "");
                        else setReqResource("");
                      }}
                      className="w-full px-3 py-2 rounded-lg border border-neutral-200 bg-white text-xs"
                    >
                      <option value="github">GitHub Organization</option>
                      <option value="jira">Jira Cloud Site</option>
                      <option value="google_calendar">Google Calendar (Workspace)</option>
                      <option value="outlook_calendar">Microsoft Outlook / 365 Calendar</option>
                    </select>
                  </div>
                </div>

                {selectedToolStatus && selectedToolStatus.status !== "connected" && (
                  <div className="rounded-lg bg-amber-50 border border-amber-200 px-3 py-2 text-[11px] text-amber-800">
                    IT has not connected <strong>{selectedToolStatus.display_name}</strong> yet.
                    Ask IT to connect it under the Worktools tab first.
                  </div>
                )}

                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                  <div className="sm:col-span-2">
                    <label className="block text-[11px] font-semibold text-neutral-500 mb-1">
                      {reqProvider === "github"
                        ? "Repository (e.g. surge-global/atlas-api)"
                        : reqProvider === "jira"
                        ? "Jira Project Key (e.g. ATLAS)"
                        : reqProvider === "outlook_calendar"
                        ? "Outlook Calendar Name / Shared Mailbox"
                        : "Google Calendar ID / Name"}
                    </label>
                    <input
                      required
                      list="discovered-worktool-resources"
                      value={reqResource}
                      onChange={(e) => setReqResource(e.target.value)}
                      placeholder={
                        reqProvider === "github"
                          ? "surge-global/atlas-api"
                          : reqProvider === "jira"
                          ? "ATLAS"
                          : "atlas-team@surge.global"
                      }
                      className="w-full px-3 py-2 rounded-lg border border-neutral-200 bg-white text-xs font-mono"
                    />
                    <datalist id="discovered-worktool-resources">
                      {(selectedToolStatus?.discovered_resources || []).map((r) => (
                        <option key={r} value={r.split(":")[0].trim()} />
                      ))}
                    </datalist>
                  </div>

                  <div>
                    <label className="block text-[11px] font-semibold text-neutral-500 mb-1">
                      Access Level
                    </label>
                    <select
                      value={reqLevel}
                      onChange={(e) => setReqLevel(e.target.value as ResourceAccessLevel)}
                      className="w-full px-3 py-2 rounded-lg border border-neutral-200 bg-white text-xs"
                    >
                      <option value="read">Read</option>
                      <option value="write">Write</option>
                      <option value="admin">Admin</option>
                    </select>
                  </div>
                </div>

                {reqProvider === "github" && (
                  <div>
                    <label className="block text-[11px] font-semibold text-neutral-500 mb-1">
                      Employee GitHub Username (Optional for live repo invite)
                    </label>
                    <input
                      value={reqExtUser}
                      onChange={(e) => setReqExtUser(e.target.value)}
                      placeholder="e.g. daniel-surge"
                      className="w-full px-3 py-2 rounded-lg border border-neutral-200 bg-white text-xs"
                    />
                  </div>
                )}

                <div>
                  <label className="block text-[11px] font-semibold text-neutral-500 mb-1">
                    Justification for IT
                  </label>
                  <input
                    required
                    minLength={3}
                    value={reqJustification}
                    onChange={(e) => setReqJustification(e.target.value)}
                    placeholder="e.g. Assigned to sprint API deliverables"
                    className="w-full px-3 py-2 rounded-lg border border-neutral-200 bg-white text-xs"
                  />
                </div>

                <div className="flex justify-end">
                  <button
                    type="submit"
                    disabled={
                      busy ||
                      !reqTargetId ||
                      (selectedToolStatus ? selectedToolStatus.status !== "connected" : false)
                    }
                    className="inline-flex items-center gap-1.5 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-4 py-2 transition cursor-pointer disabled:opacity-50"
                  >
                    <Send className="w-3.5 h-3.5" />
                    Send Access Request to IT
                  </button>
                </div>
              </form>
            )}

            <div className="space-y-2.5">
              {accessRequests.length === 0 ? (
                <p className="text-xs text-neutral-400">No resource access requests for this project yet.</p>
              ) : (
                accessRequests.map((req) => (
                  <div
                    key={req.id}
                    className="rounded-xl border border-neutral-200/80 p-3.5 flex items-start justify-between gap-3"
                  >
                    <div className="space-y-1 text-xs">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-semibold text-[#171717]">{req.target_user_name}</span>
                        <span className="text-[10px] font-bold uppercase px-2 py-0.5 rounded-full bg-[#171717] text-white">
                          {req.provider.replace("_", " ")}
                        </span>
                        <code className="font-mono text-[11px] text-[#E91D27]">
                          {req.resource_identifier}
                        </code>
                        <span className="text-[10px] uppercase font-semibold text-neutral-500">
                          ({req.access_level})
                        </span>
                      </div>
                      <div className="text-[11px] text-neutral-500">{req.justification}</div>
                      {req.worktool_sync_detail && (
                        <div className="text-[11px] text-emerald-700">{req.worktool_sync_detail}</div>
                      )}
                      {req.review_note && req.status === "rejected" && (
                        <div className="text-[11px] text-red-600">IT Note: {req.review_note}</div>
                      )}
                    </div>

                    <div className="flex flex-col items-end gap-1.5 shrink-0">
                      <span
                        className={`text-[10px] font-bold uppercase px-2 py-0.5 rounded-full ${
                          req.status === "pending"
                            ? "bg-amber-100 text-amber-900"
                            : req.status === "granted"
                            ? "bg-emerald-50 text-emerald-700"
                            : req.status === "rejected"
                            ? "bg-red-100 text-red-700"
                            : "bg-neutral-100 text-neutral-500"
                        }`}
                      >
                        {req.status}
                      </span>
                      {isAssignedPm && req.status === "pending" && (
                        <button
                          type="button"
                          onClick={() => void handleCancelAccess(req)}
                          className="text-[11px] font-semibold text-neutral-500 hover:text-red-600 cursor-pointer"
                        >
                          Cancel
                        </button>
                      )}
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
