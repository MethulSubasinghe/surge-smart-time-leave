import React, { useCallback, useEffect, useState } from "react";
import {
  Check,
  CheckCircle2,
  ClipboardList,
  Edit3,
  Link2,
  Lock,
  Power,
  Search,
  Send,
  ShieldAlert,
  ShieldOff,
  Unlock,
  UserPlus,
  Users,
  X,
  XCircle,
} from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import {
  EMPLOYMENT_DEFAULTS,
  ROLE_LABELS,
  SECTOR_CODES,
  type AccountRequest,
  type DepartmentCode,
  type DepartmentSummary,
  type EmploymentType,
  type User,
  type UserRole,
} from "../../shared/types";
import { useAuth } from "../auth/AuthContext";

const ALL_DEPARTMENTS: { code: DepartmentCode; label: string }[] = [
  { code: "design", label: "Design (Sector)" },
  { code: "marketing", label: "Marketing (Sector)" },
  { code: "technology", label: "Technology (Sector)" },
  { code: "robotics", label: "Robotics (Sector)" },
  { code: "hr", label: "HR (Internal)" },
  { code: "it", label: "IT (Internal)" },
  { code: "leadership", label: "Leadership (Internal)" },
];

type PortalSubTab = "directory" | "requests";

export const UserManagementPage: React.FC = () => {
  const { user: currentUser } = useAuth();
  const [subTab, setSubTab] = useState<PortalSubTab>("directory");
  const [users, setUsers] = useState<User[]>([]);
  const [departments, setDepartments] = useState<DepartmentSummary[]>([]);
  const [requests, setRequests] = useState<AccountRequest[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Filters
  const [deptFilter, setDeptFilter] = useState<string>("");
  const [roleFilter, setRoleFilter] = useState<string>("");
  const [employmentFilter, setEmploymentFilter] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [search, setSearch] = useState("");
  const [requestStatusFilter, setRequestStatusFilter] = useState<string>("");

  // Modals
  const [showOnboardingModal, setShowOnboardingModal] = useState(false);
  const [editingUser, setEditingUser] = useState<User | null>(null);
  const [lifecycleModal, setLifecycleModal] = useState<{
    target: User;
    requestType: "deactivation" | "reactivation";
  } | null>(null);
  const [unlockTarget, setUnlockTarget] = useState<User | null>(null);
  const [linkWorktoolsUser, setLinkWorktoolsUser] = useState<User | null>(null);
  const [reviewModal, setReviewModal] = useState<{
    request: AccountRequest;
    decision: "approve" | "reject";
  } | null>(null);

  // HR Onboarding Request form (passwordless Google SSO — IT activates the account upon approval)
  const [onboardingForm, setOnboardingForm] = useState({
    full_name: "",
    email: "",
    department_code: "technology" as DepartmentCode,
    role: "employee" as UserRole,
    job_title: "",
    employment_type: "full_time" as EmploymentType,
    weekly_capacity_hours: 40,
    contract_end_date: "",
    reason: "",
  });

  // HR Edit form
  const [editForm, setEditForm] = useState({
    email: "",
    full_name: "",
    job_title: "",
    department_code: "technology" as DepartmentCode,
    role: "employee" as UserRole,
    employment_type: "full_time" as EmploymentType,
    weekly_capacity_hours: 40,
    contract_end_date: "",
  });

  const [actionReason, setActionReason] = useState("");
  const [reviewNote, setReviewNote] = useState("");
  const [provisionEmail, setProvisionEmail] = useState("");
  const [linkJiraSite, setLinkJiraSite] = useState(true);
  const [linkGithubOrg, setLinkGithubOrg] = useState(true);
  const [unlinkJiraSite, setUnlinkJiraSite] = useState(true);
  const [unlinkGithubOrg, setUnlinkGithubOrg] = useState(true);
  const [provisionGithubUsername, setProvisionGithubUsername] = useState("");
  const [busy, setBusy] = useState(false);

  const canSeeRequests = Boolean(
    currentUser?.capabilities.can_submit_account_requests ||
      currentUser?.capabilities.can_review_account_requests ||
      currentUser?.role === "leadership"
  );

  const loadDirectory = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams();
      if (deptFilter) params.set("department_code", deptFilter);
      if (roleFilter) params.set("role", roleFilter);
      if (employmentFilter) params.set("employment_type", employmentFilter);
      if (statusFilter === "active") params.set("is_active", "true");
      if (statusFilter === "inactive") params.set("is_active", "false");
      if (search.trim()) params.set("search", search.trim());

      const reqParams = new URLSearchParams();
      if (requestStatusFilter) reqParams.set("status", requestStatusFilter);

      const [userList, deptList, reqList] = await Promise.all([
        apiRequest<User[]>(`/api/users?${params.toString()}`),
        apiRequest<DepartmentSummary[]>("/api/departments"),
        canSeeRequests
          ? apiRequest<AccountRequest[]>(`/api/account-requests?${reqParams.toString()}`)
          : Promise.resolve([]),
      ]);
      setUsers(userList);
      setDepartments(deptList);
      setRequests(reqList);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to load directory.");
    } finally {
      setLoading(false);
    }
  }, [deptFilter, roleFilter, employmentFilter, statusFilter, search, canSeeRequests, requestStatusFilter]);

  useEffect(() => {
    void loadDirectory();
  }, [loadDirectory]);

  if (!currentUser) return null;
  const caps = currentUser.capabilities;
  const pendingCount = requests.filter((r) => r.status === "pending").length;

  const openEditModal = (u: User) => {
    setEditingUser(u);
    setEditForm({
      email: u.email,
      full_name: u.full_name,
      job_title: u.job_title,
      department_code: u.department_code,
      role: u.role,
      employment_type: u.employment_type,
      weekly_capacity_hours: u.weekly_capacity_hours,
      contract_end_date: u.contract_end_date ?? "",
    });
  };

  // HR submits onboarding request to IT
  const handleSubmitOnboarding = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<AccountRequest>("/api/account-requests/onboarding", {
        method: "POST",
        body: JSON.stringify({
          ...onboardingForm,
          email: onboardingForm.email.trim() || null,
          contract_end_date: onboardingForm.contract_end_date || null,
        }),
      });
      setShowOnboardingModal(false);
      setNotice(
        `Onboarding request for ${onboardingForm.full_name} sent to IT for approval & credential provisioning.`
      );
      setOnboardingForm({
        full_name: "",
        email: "",
        department_code: "technology",
        role: "employee",
        job_title: "",
        employment_type: "full_time",
        weekly_capacity_hours: 40,
        contract_end_date: "",
        reason: "",
      });
      setSubTab("requests");
      await loadDirectory();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to submit onboarding request.");
    } finally {
      setBusy(false);
    }
  };

  // HR edits user details (source of truth)
  const handleEditUser = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingUser) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<User>(`/api/users/${editingUser.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          ...editForm,
          contract_end_date: editForm.contract_end_date || null,
        }),
      });
      setEditingUser(null);
      setNotice(`Updated account and contract details for ${editForm.full_name}.`);
      await loadDirectory();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to update user.");
    } finally {
      setBusy(false);
    }
  };

  // HR submits deactivation / reactivation request to IT
  const handleSubmitLifecycleRequest = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!lifecycleModal) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<AccountRequest>("/api/account-requests/lifecycle", {
        method: "POST",
        body: JSON.stringify({
          target_user_id: lifecycleModal.target.id,
          request_type: lifecycleModal.requestType,
          reason: actionReason.trim(),
        }),
      });
      setNotice(
        `Sent ${lifecycleModal.requestType} request for ${lifecycleModal.target.full_name} to IT for approval.`
      );
      setLifecycleModal(null);
      setActionReason("");
      setSubTab("requests");
      await loadDirectory();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to submit request.");
    } finally {
      setBusy(false);
    }
  };

  // HR cancels pending request
  const handleCancelRequest = async (req: AccountRequest) => {
    setError(null);
    setNotice(null);
    try {
      await apiRequest<AccountRequest>(`/api/account-requests/${req.id}`, {
        method: "DELETE",
      });
      setNotice("Cancelled pending account request.");
      await loadDirectory();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to cancel request.");
    }
  };

  // IT approves or rejects an HR request
  const handleReviewSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!reviewModal) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const body: Record<string, unknown> = {
        decision: reviewModal.decision,
        review_note: reviewNote.trim(),
      };
      if (
        reviewModal.decision === "approve" &&
        reviewModal.request.request_type === "onboarding"
      ) {
        body.provisioned_email = provisionEmail.trim();
        body.link_jira_site = linkJiraSite;
        body.link_github_org = linkGithubOrg;
        body.github_username = provisionGithubUsername.trim();
      } else if (
        reviewModal.decision === "approve" &&
        reviewModal.request.request_type === "deactivation"
      ) {
        body.unlink_jira_site = unlinkJiraSite;
        body.unlink_github_org = unlinkGithubOrg;
        body.github_username = provisionGithubUsername.trim();
      }

      const updated = await apiRequest<AccountRequest>(
        `/api/account-requests/${reviewModal.request.id}/review`,
        {
          method: "POST",
          body: JSON.stringify(body),
        }
      );
      setNotice(
        reviewModal.decision === "approve"
          ? `Approved ${updated.request_type} request and executed account change (logged to audit trail).`
          : `Rejected HR ${updated.request_type} request and recorded review note.`
      );
      setReviewModal(null);
      setReviewNote("");
      await loadDirectory();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to process review.");
    } finally {
      setBusy(false);
    }
  };

  // IT direct security ops: Unlock / Force Revoke Sessions
  const handleUnlockSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!unlockTarget) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<User>(`/api/users/${unlockTarget.id}/status`, {
        method: "PATCH",
        body: JSON.stringify({ action: "unlock", reason: actionReason.trim() }),
      });
      setNotice(`IT unlocked account for ${unlockTarget.full_name}.`);
      setUnlockTarget(null);
      setActionReason("");
      await loadDirectory();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unlock failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleLinkOrgWorktools = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!linkWorktoolsUser) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiRequest<{
        user: User;
        provisioning: { jira_detail: string; github_detail: string };
      }>(`/api/users/${linkWorktoolsUser.id}/provision-worktools`, {
        method: "POST",
        body: JSON.stringify({
          link_jira_site: linkJiraSite,
          link_github_org: linkGithubOrg,
          github_username: provisionGithubUsername.trim(),
          note: actionReason.trim(),
        }),
      });
      setNotice(
        `Updated worktool org links for ${res.user.full_name} — Jira: ${res.provisioning.jira_detail} GitHub: ${res.provisioning.github_detail}`
      );
      setLinkWorktoolsUser(null);
      setActionReason("");
      await loadDirectory();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to link org worktools.");
    } finally {
      setBusy(false);
    }
  };

  const handleForceRevokeSessions = async (target: User) => {
    setError(null);
    setNotice(null);
    try {
      const res = await apiRequest<{ revoked_sessions: number }>(
        `/api/users/${target.id}/revoke-sessions`,
        { method: "POST" }
      );
      setNotice(`Revoked ${res.revoked_sessions} active session(s) for ${target.full_name}.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to revoke sessions.");
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-4">
        <div className="flex items-start gap-3.5">
          <span className="w-1.5 self-stretch rounded-full bg-[#E91D27] shrink-0" />
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.14em] text-[#E91D27]">
              {caps.can_submit_account_requests
                ? "HR Source of Truth • Dual-Control"
                : caps.can_review_account_requests
                ? "IT Security & Provisioning • Dual-Control"
                : `${currentUser.department_name} Roster`}
            </p>
            <h1 className="font-display text-2xl font-extrabold text-[#171717] mt-0.5">
              {caps.can_manage_users
                ? "User Management Portal"
                : `${currentUser.department_name} Team Directory`}
            </h1>
            <p className="text-sm text-neutral-500 mt-1 max-w-2xl">
              {caps.can_submit_account_requests
                ? "HR edits employee profiles & contracts directly, and submits onboarding or deactivation requests to IT for execution."
                : caps.can_review_account_requests
                ? "Review HR account requests, unlocks, and active sessions."
                : "Read-only roster scoped to your permissions."}
            </p>
          </div>
        </div>

        {/* Strictly HR-only Onboarding Request CTA */}
        {caps.can_submit_account_requests && (
          <button
            type="button"
            onClick={() => setShowOnboardingModal(true)}
            className="inline-flex items-center gap-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-sm font-semibold px-5 py-2.5 transition-colors cursor-pointer shrink-0"
          >
            <UserPlus className="w-4 h-4" />
            Request New Account
          </button>
        )}
      </div>

      {/* Sub-tabs: Directory vs HR -> IT Requests Queue */}
      {canSeeRequests && (
        <div className="inline-flex items-center rounded-full bg-white border border-neutral-200 p-1">
          <button
            type="button"
            onClick={() => setSubTab("directory")}
            className={`inline-flex items-center gap-2 rounded-full px-4 py-1.5 text-xs font-semibold transition cursor-pointer ${
              subTab === "directory"
                ? "bg-[#171717] text-white"
                : "text-neutral-600 hover:text-[#171717]"
            }`}
          >
            <Users className="w-3.5 h-3.5" />
            Staff Directory
          </button>
          <button
            type="button"
            onClick={() => setSubTab("requests")}
            className={`inline-flex items-center gap-2 rounded-full px-4 py-1.5 text-xs font-semibold transition cursor-pointer ${
              subTab === "requests"
                ? "bg-[#171717] text-white"
                : "text-neutral-600 hover:text-[#171717]"
            }`}
          >
            <ClipboardList className="w-3.5 h-3.5" />
            HR &rarr; IT Account Requests
            {pendingCount > 0 && (
              <span className="rounded-full bg-[#E91D27] text-white text-[10px] font-bold px-2 py-0.5 tabular-nums">
                {pendingCount} pending
              </span>
            )}
          </button>
        </div>
      )}

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 flex items-center gap-2">
          <ShieldAlert className="w-4 h-4 shrink-0" />
          {error}
        </div>
      )}
      {notice && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          {notice}
        </div>
      )}

      {/* ==================== DIRECTORY TAB ==================== */}
      {subTab === "directory" && (
        <>
          {caps.can_view_full_directory && departments.length > 1 && (
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => setDeptFilter("")}
                className={`px-3.5 py-1.5 rounded-full text-xs font-semibold transition cursor-pointer ${
                  deptFilter === ""
                    ? "bg-[#171717] text-white"
                    : "bg-white border border-neutral-200 text-neutral-600 hover:border-[#171717]"
                }`}
              >
                All Units ({departments.length})
              </button>
              {departments.map((d) => (
                <button
                  key={d.code}
                  type="button"
                  onClick={() => setDeptFilter(d.code)}
                  className={`px-3.5 py-1.5 rounded-full text-xs font-semibold transition cursor-pointer ${
                    deptFilter === d.code
                      ? "bg-[#E91D27] text-white"
                      : "bg-white border border-neutral-200 text-neutral-600 hover:border-[#171717]"
                  }`}
                >
                  {d.name}
                  <span className="ml-1.5 opacity-70 tabular-nums">
                    {d.active_employee_count + (d.manager_id ? 1 : 0)}
                  </span>
                </button>
              ))}
            </div>
          )}

          <div className="bg-white rounded-2xl border border-neutral-200/90 p-4 flex flex-col sm:flex-row gap-3">
            <div className="relative flex-1">
              <Search className="w-4 h-4 text-neutral-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Search by name, email, or job title..."
                className="w-full pl-10 pr-4 py-2 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm focus:outline-none focus:bg-white focus:border-[#171717]"
              />
            </div>
            <select
              value={roleFilter}
              onChange={(e) => setRoleFilter(e.target.value)}
              className="px-3.5 py-2 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm focus:outline-none focus:border-[#171717]"
            >
              <option value="">All Roles</option>
              <option value="leadership">Leadership</option>
              <option value="manager">Manager</option>
              <option value="project_manager">Project Manager</option>
              <option value="employee">Employee</option>
            </select>
            <select
              value={employmentFilter}
              onChange={(e) => setEmploymentFilter(e.target.value)}
              className="px-3.5 py-2 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm focus:outline-none focus:border-[#171717]"
            >
              <option value="">All Contract Types</option>
              <option value="full_time">Full-Time (40h)</option>
              <option value="part_time">Part-Time (20h)</option>
              <option value="intern">Intern (30h)</option>
              <option value="consultant">Consultant (40h)</option>
            </select>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="px-3.5 py-2 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm focus:outline-none focus:border-[#171717]"
            >
              <option value="all">All Statuses</option>
              <option value="active">Active Only</option>
              <option value="inactive">Deactivated</option>
            </select>
          </div>

          <div className="bg-white rounded-2xl border border-neutral-200/90 overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-neutral-200 bg-[#FAFAFB] text-[11px] font-bold uppercase tracking-wider text-neutral-500">
                    <th className="py-3.5 px-5">Person</th>
                    <th className="py-3.5 px-4">Department &amp; Role</th>
                    <th className="py-3.5 px-4">Contracted Time</th>
                    <th className="py-3.5 px-4">Reports To</th>
                    <th className="py-3.5 px-4">Security Status</th>
                    {caps.can_manage_users && <th className="py-3.5 px-5 text-right">Actions</th>}
                  </tr>
                </thead>
                <tbody className="divide-y divide-neutral-100 text-sm">
                  {loading ? (
                    <tr>
                      <td colSpan={6} className="py-12 text-center text-neutral-400">
                        Loading Surge directory...
                      </td>
                    </tr>
                  ) : users.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="py-12 text-center text-neutral-400">
                        No matching accounts found.
                      </td>
                    </tr>
                  ) : (
                    users.map((u) => {
                      const empMeta = EMPLOYMENT_DEFAULTS[u.employment_type];
                      return (
                        <tr key={u.id} className="hover:bg-neutral-50/70 transition-colors">
                          <td className="py-3.5 px-5">
                            <div className="font-semibold text-[#171717]">{u.full_name}</div>
                            <div className="text-xs text-neutral-500">{u.email}</div>
                            {u.job_title && (
                              <div className="text-[11px] text-neutral-400 mt-0.5">{u.job_title}</div>
                            )}
                          </td>

                          <td className="py-3.5 px-4">
                            <div className="font-semibold text-xs text-[#171717]">
                              {u.department_name}
                            </div>
                            <div className="mt-1 flex flex-wrap items-center gap-1.5">
                              <span
                                className={`inline-block text-[10px] font-bold uppercase tracking-wider px-2 py-0.5 rounded-full ${
                                  u.role === "leadership"
                                    ? "bg-[#171717] text-white"
                                    : u.role === "manager"
                                    ? "bg-amber-100 text-amber-900"
                                    : u.role === "project_manager"
                                    ? "bg-[#E91D27]/10 text-[#E91D27]"
                                    : "bg-neutral-100 text-neutral-600"
                                }`}
                              >
                                {ROLE_LABELS[u.role]}
                              </span>
                            </div>
                          </td>

                          <td className="py-3.5 px-4">
                            <div className="font-semibold text-[#171717] tabular-nums">
                              {u.weekly_capacity_hours}h / wk
                            </div>
                            <div className="text-xs text-neutral-500">
                              {empMeta.label}
                              {u.contract_end_date ? ` • Ends ${u.contract_end_date}` : ""}
                            </div>
                          </td>

                          <td className="py-3.5 px-4 text-xs text-neutral-600">
                            {u.manager_name ??
                              (u.role === "leadership" ? "Executive" : "Dept Head")}
                          </td>

                          <td className="py-3.5 px-4">
                            <div className="flex flex-col gap-1 items-start">
                              {!u.is_active ? (
                                <span className="inline-flex items-center gap-1 rounded-full bg-neutral-200 text-neutral-600 text-xs font-semibold px-2.5 py-0.5">
                                  Deactivated
                                </span>
                              ) : u.is_locked ? (
                                <span className="inline-flex items-center gap-1 rounded-full bg-red-100 text-red-700 text-xs font-semibold px-2.5 py-0.5">
                                  <Lock className="w-3 h-3" />
                                  Locked
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 text-emerald-700 text-xs font-semibold px-2.5 py-0.5">
                                  Active
                                </span>
                              )}
                              {(u.jira_site_linked || u.github_org_linked) && (
                                <div className="flex items-center gap-1">
                                  {u.jira_site_linked && (
                                    <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-blue-50 text-blue-700">
                                      Jira
                                    </span>
                                  )}
                                  {u.github_org_linked && (
                                    <span className="text-[10px] font-semibold px-1.5 py-0.5 rounded bg-neutral-100 text-neutral-700">
                                      GitHub
                                    </span>
                                  )}
                                </div>
                              )}
                            </div>
                          </td>

                          {caps.can_manage_users && (
                            <td className="py-3.5 px-5 text-right">
                              <div className="inline-flex items-center gap-1">
                                {/* Strictly HR-only: Edit Profile & Contract */}
                                {caps.can_edit_users && (
                                  <button
                                    type="button"
                                    onClick={() => openEditModal(u)}
                                    title="HR Edit profile & contract"
                                    className="p-1.5 rounded-lg text-neutral-500 hover:text-[#171717] hover:bg-neutral-100 transition cursor-pointer"
                                  >
                                    <Edit3 className="w-4 h-4" />
                                  </button>
                                )}

                                {/* Strictly HR-only: Request Deactivation / Reactivation to IT */}
                                {caps.can_submit_account_requests && u.id !== currentUser.id && (
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setLifecycleModal({
                                        target: u,
                                        requestType: u.is_active ? "deactivation" : "reactivation",
                                      });
                                      setActionReason("");
                                    }}
                                    title={
                                      u.is_active
                                        ? "HR: Request account deactivation from IT"
                                        : "HR: Request account reactivation from IT"
                                    }
                                    className={`p-1.5 rounded-lg transition cursor-pointer ${
                                      u.is_active
                                        ? "text-neutral-500 hover:text-red-600 hover:bg-red-50"
                                        : "text-emerald-600 hover:bg-emerald-50"
                                    }`}
                                  >
                                    <Power className="w-4 h-4" />
                                  </button>
                                )}

                                {/* Strictly IT-only: Security Ops */}
                                {caps.can_run_security_ops && u.is_locked && (
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setUnlockTarget(u);
                                      setActionReason("");
                                    }}
                                    title="IT Unlock account"
                                    className="p-1.5 rounded-lg text-amber-600 hover:bg-amber-50 transition cursor-pointer"
                                  >
                                    <Unlock className="w-4 h-4" />
                                  </button>
                                )}

                                {caps.can_run_security_ops && (
                                  <>
                                    {u.is_active && (
                                      <button
                                        type="button"
                                        onClick={() => {
                                          setLinkWorktoolsUser(u);
                                          setLinkJiraSite(true);
                                          setLinkGithubOrg(true);
                                          setProvisionGithubUsername(u.github_username ?? "");
                                          setActionReason("");
                                        }}
                                        title="IT Link Jira site & GitHub organization"
                                        className="p-1.5 rounded-lg text-neutral-500 hover:text-[#171717] hover:bg-neutral-100 transition cursor-pointer"
                                      >
                                        <Link2 className="w-4 h-4" />
                                      </button>
                                    )}
                                    <button
                                      type="button"
                                      onClick={() => void handleForceRevokeSessions(u)}
                                      title="IT Revoke active sessions"
                                      className="p-1.5 rounded-lg text-neutral-500 hover:text-[#E91D27] hover:bg-red-50 transition cursor-pointer"
                                    >
                                      <ShieldOff className="w-4 h-4" />
                                    </button>
                                  </>
                                )}
                              </div>
                            </td>
                          )}
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}

      {/* ==================== HR -> IT ACCOUNT REQUESTS TAB ==================== */}
      {subTab === "requests" && canSeeRequests && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-neutral-500">
              Dual-control workflow: <strong>HR</strong> submits employee details &amp; offboarding
              requests as the source of truth; <strong>IT</strong> approves and executes account
              creation or deactivation.
            </p>
            <select
              value={requestStatusFilter}
              onChange={(e) => setRequestStatusFilter(e.target.value)}
              className="px-3.5 py-1.5 rounded-full border border-neutral-200 bg-white text-xs font-semibold"
            >
              <option value="">All Request Statuses</option>
              <option value="pending">Pending IT Approval</option>
              <option value="approved">Approved</option>
              <option value="rejected">Rejected</option>
              <option value="cancelled">Cancelled</option>
            </select>
          </div>

          <div className="space-y-3">
            {requests.length === 0 ? (
              <div className="bg-white rounded-2xl border border-neutral-200/90 p-10 text-center text-sm text-neutral-400">
                No account requests found.
              </div>
            ) : (
              requests.map((req) => {
                const payload = req.payload_json || {};
                const empType = String(payload.employment_type || "full_time") as EmploymentType;
                const empLabel = EMPLOYMENT_DEFAULTS[empType]?.label ?? empType;

                return (
                  <div
                    key={req.id}
                    className="bg-white rounded-2xl border border-neutral-200/90 p-5 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4"
                  >
                    <div className="space-y-1.5">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`text-[10px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full ${
                            req.request_type === "onboarding"
                              ? "bg-blue-50 text-blue-700"
                              : req.request_type === "deactivation"
                              ? "bg-red-50 text-red-700"
                              : "bg-emerald-50 text-emerald-700"
                          }`}
                        >
                          {req.request_type}
                        </span>
                        <span
                          className={`text-[10px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full ${
                            req.status === "pending"
                              ? "bg-amber-100 text-amber-900"
                              : req.status === "approved"
                              ? "bg-emerald-50 text-emerald-700"
                              : req.status === "rejected"
                              ? "bg-red-100 text-red-700"
                              : "bg-neutral-100 text-neutral-500"
                          }`}
                        >
                          {req.status === "pending" ? "Pending IT Approval" : req.status}
                        </span>
                        <span className="text-[11px] text-neutral-400 tabular-nums">
                          Submitted {new Date(req.created_at).toLocaleString()} by{" "}
                          <strong className="text-neutral-600">{req.requested_by_name}</strong>
                        </span>
                      </div>

                      <div className="font-display text-base font-bold text-[#171717]">
                        {String(payload.full_name || req.target_user_name || "Employee")}
                        <span className="ml-2 font-sans text-xs font-normal text-neutral-500">
                          {String(payload.email || req.target_user_email || "")}
                        </span>
                      </div>

                      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-neutral-600">
                        <span>
                          Dept: <strong>{String(payload.department_name || payload.department_code || "")}</strong>
                        </span>
                        <span>
                          Role: <strong className="capitalize">{String(payload.role || "")}</strong>
                        </span>
                        {req.request_type === "onboarding" && (
                          <>
                            <span>
                              Contract:{" "}
                              <strong>
                                {empLabel} ({String(payload.weekly_capacity_hours ?? 40)}h/wk)
                              </strong>
                            </span>
                            {Boolean(payload.job_title) && (
                              <span>
                                Title: <strong>{String(payload.job_title)}</strong>
                              </span>
                            )}
                            {Boolean(payload.contract_end_date) && (
                              <span>
                                Ends: <strong>{String(payload.contract_end_date)}</strong>
                              </span>
                            )}
                          </>
                        )}
                      </div>

                      <p className="text-xs text-neutral-500 pt-1">
                        <span className="font-semibold text-neutral-700">HR Note:</span> {req.reason}
                      </p>
                      {req.reviewed_by_name && (
                        <p className="text-xs text-neutral-500">
                          <span className="font-semibold text-neutral-700">
                            IT Decision ({req.reviewed_by_name}):
                          </span>{" "}
                          {req.review_note || "Processed"}
                        </p>
                      )}
                      {Boolean(payload.provisioning) && (
                        <p className="text-[11px] text-neutral-500">
                          <span className="font-semibold text-neutral-700">Provisioned:</span>{" "}
                          Jira — {String((payload.provisioning as Record<string, unknown>).jira_detail || "")} &bull;{" "}
                          GitHub — {String((payload.provisioning as Record<string, unknown>).github_detail || "")}
                        </p>
                      )}
                      {Boolean(payload.deprovisioning) && (
                        <p className="text-[11px] text-neutral-500">
                          <span className="font-semibold text-neutral-700">Access Removed:</span>{" "}
                          Jira — {String((payload.deprovisioning as Record<string, unknown>).jira_detail || "")} &bull;{" "}
                          GitHub — {String((payload.deprovisioning as Record<string, unknown>).github_detail || "")}
                        </p>
                      )}
                    </div>

                    {/* Action Controls */}
                    <div className="flex items-center gap-2 shrink-0">
                      {req.status === "pending" && caps.can_review_account_requests && (
                        <>
                          <button
                            type="button"
                            onClick={() => {
                              setReviewModal({ request: req, decision: "approve" });
                              setReviewNote("");
                              setProvisionEmail(String(req.payload_json?.email || ""));
                              setLinkJiraSite(true);
                              setLinkGithubOrg(true);
                              setUnlinkJiraSite(true);
                              setUnlinkGithubOrg(true);
                              setProvisionGithubUsername(
                                String(req.payload_json?.github_username || "")
                              );
                            }}
                            className="inline-flex items-center gap-1.5 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-4 py-2 transition cursor-pointer"
                          >
                            <Check className="w-3.5 h-3.5" />
                            {req.request_type === "onboarding"
                              ? "Provision & Approve"
                              : req.request_type === "deactivation"
                              ? "Approve & Deactivate"
                              : "Approve & Reactivate"}
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setReviewModal({ request: req, decision: "reject" });
                              setReviewNote("");
                            }}
                            className="inline-flex items-center gap-1.5 rounded-full border border-neutral-200 hover:border-red-300 hover:bg-red-50 hover:text-red-700 text-neutral-700 text-xs font-semibold px-4 py-2 transition cursor-pointer"
                          >
                            <XCircle className="w-3.5 h-3.5" />
                            Reject
                          </button>
                        </>
                      )}

                      {req.status === "pending" && caps.can_submit_account_requests && (
                        <button
                          type="button"
                          onClick={() => void handleCancelRequest(req)}
                          className="inline-flex items-center gap-1 rounded-full border border-neutral-200 hover:bg-neutral-100 text-neutral-600 text-xs font-semibold px-3.5 py-1.5 cursor-pointer"
                        >
                          Cancel Request
                        </button>
                      )}
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </div>
      )}

      {/* ==================== HR ONBOARDING REQUEST MODAL ==================== */}
      {showOnboardingModal && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 w-full max-w-lg p-6 shadow-xl">
            <div className="flex items-center justify-between mb-2">
              <h2 className="font-display text-lg font-bold text-[#171717]">
                HR Onboarding Request &rarr; IT
              </h2>
              <button
                type="button"
                onClick={() => setShowOnboardingModal(false)}
                className="p-1 rounded-lg text-neutral-400 hover:text-[#171717] cursor-pointer"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
            <p className="text-xs text-neutral-500 mb-4">
              Submit employee details to IT for account approval and provisioning.
            </p>

            <form onSubmit={handleSubmitOnboarding} className="space-y-3.5">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Full Name</label>
                  <input
                    required
                    value={onboardingForm.full_name}
                    onChange={(e) =>
                      setOnboardingForm({ ...onboardingForm, full_name: e.target.value })
                    }
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">
                    Proposed Email (Optional)
                  </label>
                  <input
                    type="email"
                    value={onboardingForm.email}
                    onChange={(e) =>
                      setOnboardingForm({ ...onboardingForm, email: e.target.value })
                    }
                    placeholder="IT assigns Google account"
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Department</label>
                  <select
                    value={onboardingForm.department_code}
                    onChange={(e) => {
                      const dept = e.target.value as DepartmentCode;
                      const isSector = SECTOR_CODES.includes(dept);
                      let nextRole: UserRole = onboardingForm.role;
                      if (dept === "leadership") {
                        nextRole = "leadership";
                      } else if (nextRole === "leadership" || (!isSector && nextRole === "project_manager")) {
                        nextRole = "employee";
                      }
                      setOnboardingForm({
                        ...onboardingForm,
                        department_code: dept,
                        role: nextRole,
                      });
                    }}
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  >
                    {ALL_DEPARTMENTS.map((d) => (
                      <option key={d.code} value={d.code}>
                        {d.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Hierarchy Role</label>
                  <select
                    value={onboardingForm.role}
                    onChange={(e) =>
                      setOnboardingForm({ ...onboardingForm, role: e.target.value as UserRole })
                    }
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  >
                    {onboardingForm.department_code === "leadership" ? (
                      <option value="leadership">Leadership</option>
                    ) : (
                      <>
                        <option value="employee">Employee</option>
                        {SECTOR_CODES.includes(onboardingForm.department_code) && (
                          <option value="project_manager">Project Manager</option>
                        )}
                        <option value="manager">Department Manager</option>
                      </>
                    )}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">
                    Employment Type
                  </label>
                  <select
                    value={onboardingForm.employment_type}
                    onChange={(e) => {
                      const emp = e.target.value as EmploymentType;
                      setOnboardingForm({
                        ...onboardingForm,
                        employment_type: emp,
                        weekly_capacity_hours: EMPLOYMENT_DEFAULTS[emp].hours,
                      });
                    }}
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  >
                    <option value="full_time">Full-Time (40h default)</option>
                    <option value="part_time">Part-Time (20h default)</option>
                    <option value="intern">Intern (30h default)</option>
                    <option value="consultant">Consultant (40h default)</option>
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">
                    Contracted Hours / Week
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={80}
                    step={0.5}
                    required
                    value={onboardingForm.weekly_capacity_hours}
                    onChange={(e) =>
                      setOnboardingForm({
                        ...onboardingForm,
                        weekly_capacity_hours: Number(e.target.value),
                      })
                    }
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm tabular-nums"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Job Title</label>
                  <input
                    value={onboardingForm.job_title}
                    onChange={(e) =>
                      setOnboardingForm({ ...onboardingForm, job_title: e.target.value })
                    }
                    placeholder="e.g. Product Designer"
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">
                    Contract End Date (Optional)
                  </label>
                  <input
                    type="date"
                    value={onboardingForm.contract_end_date}
                    onChange={(e) =>
                      setOnboardingForm({ ...onboardingForm, contract_end_date: e.target.value })
                    }
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-neutral-500 mb-1">
                  Onboarding Justification / HR Notes
                </label>
                <input
                  required
                  minLength={3}
                  value={onboardingForm.reason}
                  onChange={(e) =>
                    setOnboardingForm({ ...onboardingForm, reason: e.target.value })
                  }
                  placeholder="e.g. Signed offer letter starting Jan 2027"
                  className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                />
              </div>

              <div className="pt-2 flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setShowOnboardingModal(false)}
                  className="px-4 py-2 rounded-full text-sm font-semibold text-neutral-600 hover:bg-neutral-100 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex items-center gap-1.5 px-5 py-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-sm font-semibold transition cursor-pointer disabled:opacity-50"
                >
                  <Send className="w-3.5 h-3.5" />
                  {busy ? "Sending..." : "Send to IT"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ==================== HR EDIT USER MODAL ==================== */}
      {editingUser && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 w-full max-w-lg p-6 shadow-xl">
            <div className="flex items-center justify-between mb-5">
              <h2 className="font-display text-lg font-bold text-[#171717]">
                HR Edit Profile &amp; Contract &mdash; {editingUser.full_name}
              </h2>
              <button
                type="button"
                onClick={() => setEditingUser(null)}
                className="p-1 rounded-lg text-neutral-400 hover:text-[#171717] cursor-pointer"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <form onSubmit={handleEditUser} className="space-y-3.5">
              <div>
                <label className="block text-xs font-semibold text-neutral-500 mb-1">
                  Work Email
                </label>
                <input
                  type="email"
                  required
                  value={editForm.email}
                  onChange={(e) => setEditForm({ ...editForm, email: e.target.value })}
                  placeholder="name@surge.global"
                  className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Full Name</label>
                  <input
                    required
                    value={editForm.full_name}
                    onChange={(e) => setEditForm({ ...editForm, full_name: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Job Title</label>
                  <input
                    value={editForm.job_title}
                    onChange={(e) => setEditForm({ ...editForm, job_title: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Department</label>
                  <select
                    value={editForm.department_code}
                    onChange={(e) => {
                      const dept = e.target.value as DepartmentCode;
                      const isSector = SECTOR_CODES.includes(dept);
                      let nextRole: UserRole = editForm.role;
                      if (dept === "leadership") {
                        nextRole = "leadership";
                      } else if (nextRole === "leadership" || (!isSector && nextRole === "project_manager")) {
                        nextRole = "employee";
                      }
                      setEditForm({
                        ...editForm,
                        department_code: dept,
                        role: nextRole,
                      });
                    }}
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  >
                    {ALL_DEPARTMENTS.map((d) => (
                      <option key={d.code} value={d.code}>
                        {d.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Role</label>
                  <select
                    value={editForm.role}
                    onChange={(e) => setEditForm({ ...editForm, role: e.target.value as UserRole })}
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  >
                    {editForm.department_code === "leadership" ? (
                      <option value="leadership">Leadership</option>
                    ) : (
                      <>
                        <option value="employee">Employee</option>
                        {SECTOR_CODES.includes(editForm.department_code) && (
                          <option value="project_manager">Project Manager</option>
                        )}
                        <option value="manager">Department Manager</option>
                      </>
                    )}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">
                    Employment Type
                  </label>
                  <select
                    value={editForm.employment_type}
                    onChange={(e) => {
                      const emp = e.target.value as EmploymentType;
                      setEditForm({
                        ...editForm,
                        employment_type: emp,
                        weekly_capacity_hours: EMPLOYMENT_DEFAULTS[emp].hours,
                      });
                    }}
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  >
                    <option value="full_time">Full-Time</option>
                    <option value="part_time">Part-Time</option>
                    <option value="intern">Intern</option>
                    <option value="consultant">Consultant</option>
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">
                    Contracted Hours / Week
                  </label>
                  <input
                    type="number"
                    min={1}
                    max={80}
                    step={0.5}
                    required
                    value={editForm.weekly_capacity_hours}
                    onChange={(e) =>
                      setEditForm({ ...editForm, weekly_capacity_hours: Number(e.target.value) })
                    }
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm tabular-nums"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-neutral-500 mb-1">
                  Contract End Date (Optional)
                </label>
                <input
                  type="date"
                  value={editForm.contract_end_date}
                  onChange={(e) => setEditForm({ ...editForm, contract_end_date: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                />
              </div>

              <div className="pt-2 flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setEditingUser(null)}
                  className="px-4 py-2 rounded-full text-sm font-semibold text-neutral-600 hover:bg-neutral-100 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="px-5 py-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-sm font-semibold transition cursor-pointer disabled:opacity-50"
                >
                  {busy ? "Saving..." : "Save Changes"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ==================== HR DEACTIVATION / REACTIVATION REQUEST MODAL ==================== */}
      {lifecycleModal && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 w-full max-w-md p-6 shadow-xl">
            <h2 className="font-display text-lg font-bold text-[#171717] capitalize">
              Request {lifecycleModal.requestType} &rarr; IT
            </h2>
            <p className="text-xs text-neutral-500 mt-1 mb-4">
              Target: <strong>{lifecycleModal.target.full_name}</strong> ({lifecycleModal.target.email}
              ). HR submits the request; IT reviews and executes the account status change.
            </p>
            <form onSubmit={handleSubmitLifecycleRequest} className="space-y-3">
              <div>
                <label className="block text-xs font-semibold text-neutral-500 mb-1">
                  HR Reason (Required for Audit Log)
                </label>
                <input
                  required
                  minLength={3}
                  value={actionReason}
                  onChange={(e) => setActionReason(e.target.value)}
                  placeholder="e.g. Last working day completed / contract ended"
                  className="w-full px-3.5 py-2 rounded-xl border border-neutral-200 text-sm"
                />
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setLifecycleModal(null)}
                  className="px-4 py-2 rounded-full text-sm font-semibold text-neutral-600 hover:bg-neutral-100 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="inline-flex items-center gap-1.5 px-5 py-2 rounded-full bg-[#E91D27] hover:bg-[#C8141E] text-white text-sm font-semibold cursor-pointer disabled:opacity-50"
                >
                  <Send className="w-3.5 h-3.5" />
                  Send to IT
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ==================== IT REVIEW MODAL (APPROVE / REJECT HR REQUEST) ==================== */}
      {reviewModal && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 w-full max-w-md p-6 shadow-xl">
            <h2 className="font-display text-lg font-bold text-[#171717] capitalize">
              IT {reviewModal.decision} &mdash; {reviewModal.request.request_type} Request
            </h2>
            <p className="text-xs text-neutral-500 mt-1 mb-4">
              Requested by <strong>{reviewModal.request.requested_by_name}</strong> for{" "}
              <strong>
                {String(
                  reviewModal.request.payload_json?.full_name ||
                    reviewModal.request.target_user_name ||
                    ""
                )}
              </strong>{" "}
              ({String(reviewModal.request.payload_json?.email || reviewModal.request.target_user_email || "")}).
            </p>

            <form onSubmit={handleReviewSubmit} className="space-y-3">
              {reviewModal.decision === "approve" &&
                reviewModal.request.request_type === "onboarding" && (
                  <div className="space-y-3 rounded-xl bg-[#F7F7F8] border border-neutral-200/80 p-3.5">
                    <div>
                      <label className="block text-xs font-semibold text-neutral-600 mb-1">
                        Created Google Account Email *
                      </label>
                      <input
                        type="email"
                        required
                        value={provisionEmail}
                        onChange={(e) => setProvisionEmail(e.target.value)}
                        placeholder="employee@surge.global"
                        className="w-full px-3 py-2 rounded-xl border border-neutral-200 bg-white text-sm"
                      />
                    </div>

                    <div className="space-y-2 pt-1">
                      <div className="text-[11px] font-semibold uppercase tracking-wider text-neutral-500">
                        Organization Worktool Links
                      </div>
                      <label className="flex items-center gap-2 text-xs text-neutral-700 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={linkJiraSite}
                          onChange={(e) => setLinkJiraSite(e.target.checked)}
                          className="rounded border-neutral-300 accent-[#E91D27]"
                        />
                        Link account to company Jira site
                      </label>
                      <label className="flex items-center gap-2 text-xs text-neutral-700 cursor-pointer">
                        <input
                          type="checkbox"
                          checked={linkGithubOrg}
                          onChange={(e) => setLinkGithubOrg(e.target.checked)}
                          className="rounded border-neutral-300 accent-[#E91D27]"
                        />
                        Link account to company GitHub organization
                      </label>
                      {linkGithubOrg && (
                        <input
                          type="text"
                          value={provisionGithubUsername}
                          onChange={(e) => setProvisionGithubUsername(e.target.value)}
                          placeholder="GitHub username (optional — invites by email if blank)"
                          className="w-full px-3 py-1.5 rounded-lg border border-neutral-200 bg-white text-xs"
                        />
                      )}
                    </div>
                  </div>
                )}

              {reviewModal.decision === "approve" &&
                reviewModal.request.request_type === "deactivation" && (
                  <div className="space-y-2 rounded-xl bg-red-50/60 border border-red-200/70 p-3.5">
                    <div className="text-[11px] font-semibold uppercase tracking-wider text-red-700">
                      Revoke Organization Worktool Access
                    </div>
                    <label className="flex items-center gap-2 text-xs text-neutral-700 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={unlinkJiraSite}
                        onChange={(e) => setUnlinkJiraSite(e.target.checked)}
                        className="rounded border-neutral-300 accent-[#E91D27]"
                      />
                      Remove account from company Jira site
                    </label>
                    <label className="flex items-center gap-2 text-xs text-neutral-700 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={unlinkGithubOrg}
                        onChange={(e) => setUnlinkGithubOrg(e.target.checked)}
                        className="rounded border-neutral-300 accent-[#E91D27]"
                      />
                      Remove account from company GitHub organization
                    </label>
                    {unlinkGithubOrg && (
                      <input
                        type="text"
                        value={provisionGithubUsername}
                        onChange={(e) => setProvisionGithubUsername(e.target.value)}
                        placeholder="GitHub username (optional — cancels pending invite by email if blank)"
                        className="w-full px-3 py-1.5 rounded-lg border border-neutral-200 bg-white text-xs"
                      />
                    )}
                  </div>
                )}

              <div>
                <label className="block text-xs font-semibold text-neutral-500 mb-1">
                  IT Review Note {reviewModal.decision === "reject" ? "(Required)" : "(Optional)"}
                </label>
                <input
                  required={reviewModal.decision === "reject"}
                  minLength={reviewModal.decision === "reject" ? 3 : 0}
                  value={reviewNote}
                  onChange={(e) => setReviewNote(e.target.value)}
                  placeholder={
                    reviewModal.decision === "approve"
                      ? "e.g. Provisioned Google SSO & hardware access"
                      : "Explain why IT rejected this request..."
                  }
                  className="w-full px-3.5 py-2 rounded-xl border border-neutral-200 text-sm"
                />
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setReviewModal(null)}
                  className="px-4 py-2 rounded-full text-sm font-semibold text-neutral-600 hover:bg-neutral-100 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className={`px-5 py-2 rounded-full text-white text-sm font-semibold capitalize cursor-pointer disabled:opacity-50 ${
                    reviewModal.decision === "approve"
                      ? "bg-[#171717] hover:bg-[#E91D27]"
                      : "bg-red-600 hover:bg-red-700"
                  }`}
                >
                  Confirm {reviewModal.decision}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ==================== IT LINK ORG WORKTOOLS MODAL ==================== */}
      {linkWorktoolsUser && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 w-full max-w-md p-6 shadow-xl">
            <h2 className="font-display text-lg font-bold text-[#171717]">
              Link Org Worktools &mdash; {linkWorktoolsUser.full_name}
            </h2>
            <p className="text-xs text-neutral-500 mt-1 mb-4">
              Account: <strong>{linkWorktoolsUser.email}</strong> (site &amp; organization access only).
            </p>
            <form onSubmit={handleLinkOrgWorktools} className="space-y-3">
              <div className="space-y-2 rounded-xl bg-[#F7F7F8] border border-neutral-200/80 p-3.5">
                <label className="flex items-center gap-2 text-xs text-neutral-700 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={linkJiraSite}
                    onChange={(e) => setLinkJiraSite(e.target.checked)}
                    className="rounded border-neutral-300 accent-[#E91D27]"
                  />
                  Link to company Jira site
                </label>
                <label className="flex items-center gap-2 text-xs text-neutral-700 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={linkGithubOrg}
                    onChange={(e) => setLinkGithubOrg(e.target.checked)}
                    className="rounded border-neutral-300 accent-[#E91D27]"
                  />
                  Link to company GitHub organization
                </label>
                {linkGithubOrg && (
                  <input
                    type="text"
                    value={provisionGithubUsername}
                    onChange={(e) => setProvisionGithubUsername(e.target.value)}
                    placeholder="GitHub username (optional)"
                    className="w-full px-3 py-1.5 rounded-lg border border-neutral-200 bg-white text-xs"
                  />
                )}
              </div>
              <input
                value={actionReason}
                onChange={(e) => setActionReason(e.target.value)}
                placeholder="IT note (optional)"
                className="w-full px-3.5 py-2 rounded-xl border border-neutral-200 text-sm"
              />
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setLinkWorktoolsUser(null)}
                  className="px-4 py-2 rounded-full text-sm font-semibold text-neutral-600 hover:bg-neutral-100 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy || (!linkJiraSite && !linkGithubOrg)}
                  className="px-5 py-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-sm font-semibold cursor-pointer disabled:opacity-50"
                >
                  {busy ? "Linking..." : "Link Worktools"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ==================== IT UNLOCK MODAL ==================== */}
      {unlockTarget && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 w-full max-w-md p-6 shadow-xl">
            <h2 className="font-display text-lg font-bold text-[#171717]">
              IT Unlock Account &mdash; {unlockTarget.full_name}
            </h2>
            <p className="text-xs text-neutral-500 mt-1 mb-4">
              Clears account lockout so the user can sign in via Google again immediately.
            </p>
            <form onSubmit={handleUnlockSubmit} className="space-y-3">
              <input
                required
                minLength={3}
                value={actionReason}
                onChange={(e) => setActionReason(e.target.value)}
                placeholder="IT Ticket / Verification note..."
                className="w-full px-3.5 py-2 rounded-xl border border-neutral-200 text-sm"
              />
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setUnlockTarget(null)}
                  className="px-4 py-2 rounded-full text-sm font-semibold text-neutral-600 hover:bg-neutral-100 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="px-5 py-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-sm font-semibold cursor-pointer disabled:opacity-50"
                >
                  Unlock Account
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
