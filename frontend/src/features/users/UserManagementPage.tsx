import React, { useCallback, useEffect, useState } from "react";
import {
  Award,
  CheckCircle2,
  Edit3,
  KeyRound,
  Lock,
  Power,
  Search,
  ShieldAlert,
  ShieldOff,
  Unlock,
  UserPlus,
  X,
} from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import {
  EMPLOYMENT_DEFAULTS,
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

export const UserManagementPage: React.FC = () => {
  const { user: currentUser } = useAuth();
  const [users, setUsers] = useState<User[]>([]);
  const [departments, setDepartments] = useState<DepartmentSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Filters
  const [deptFilter, setDeptFilter] = useState<string>("");
  const [employmentFilter, setEmploymentFilter] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [search, setSearch] = useState("");

  // Modals
  const [showCreateModal, setShowCreateModal] = useState(false);
  const [editingUser, setEditingUser] = useState<User | null>(null);
  const [statusModal, setStatusModal] = useState<{
    target: User;
    action: "activate" | "deactivate" | "unlock";
  } | null>(null);
  const [resetPwUser, setResetPwUser] = useState<User | null>(null);

  // Form states
  const [createForm, setCreateForm] = useState({
    full_name: "",
    email: "",
    password: "SurgeUser2026!",
    department_code: "technology" as DepartmentCode,
    role: "employee" as UserRole,
    job_title: "",
    employment_type: "full_time" as EmploymentType,
    weekly_capacity_hours: 40,
    contract_end_date: "",
  });

  const [editForm, setEditForm] = useState({
    full_name: "",
    job_title: "",
    department_code: "technology" as DepartmentCode,
    role: "employee" as UserRole,
    employment_type: "full_time" as EmploymentType,
    weekly_capacity_hours: 40,
    contract_end_date: "",
  });

  const [actionReason, setActionReason] = useState("");
  const [resetNewPassword, setResetNewPassword] = useState("SurgeReset2026!");
  const [busy, setBusy] = useState(false);

  const loadDirectory = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams();
      if (deptFilter) params.set("department_code", deptFilter);
      if (employmentFilter) params.set("employment_type", employmentFilter);
      if (statusFilter === "active") params.set("is_active", "true");
      if (statusFilter === "inactive") params.set("is_active", "false");
      if (search.trim()) params.set("search", search.trim());

      const [userList, deptList] = await Promise.all([
        apiRequest<User[]>(`/api/users?${params.toString()}`),
        apiRequest<DepartmentSummary[]>("/api/departments"),
      ]);
      setUsers(userList);
      setDepartments(deptList);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to load directory.");
    } finally {
      setLoading(false);
    }
  }, [deptFilter, employmentFilter, statusFilter, search]);

  useEffect(() => {
    void loadDirectory();
  }, [loadDirectory]);

  if (!currentUser) return null;
  const caps = currentUser.capabilities;

  const openEditModal = (u: User) => {
    setEditingUser(u);
    setEditForm({
      full_name: u.full_name,
      job_title: u.job_title,
      department_code: u.department_code,
      role: u.role,
      employment_type: u.employment_type,
      weekly_capacity_hours: u.weekly_capacity_hours,
      contract_end_date: u.contract_end_date ?? "",
    });
  };

  const handleCreateUser = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<User>("/api/users", {
        method: "POST",
        body: JSON.stringify({
          ...createForm,
          contract_end_date: createForm.contract_end_date || null,
        }),
      });
      setShowCreateModal(false);
      setNotice(`Provisioned account for ${createForm.full_name} (${createForm.email}).`);
      setCreateForm({
        full_name: "",
        email: "",
        password: "SurgeUser2026!",
        department_code: "technology",
        role: "employee",
        job_title: "",
        employment_type: "full_time",
        weekly_capacity_hours: 40,
        contract_end_date: "",
      });
      await loadDirectory();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to create user.");
    } finally {
      setBusy(false);
    }
  };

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
      setNotice(`Updated account and contract for ${editForm.full_name}.`);
      await loadDirectory();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to update user.");
    } finally {
      setBusy(false);
    }
  };

  const handleStatusSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!statusModal) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<User>(`/api/users/${statusModal.target.id}/status`, {
        method: "PATCH",
        body: JSON.stringify({
          action: statusModal.action,
          reason: actionReason.trim(),
        }),
      });
      setNotice(
        `Account ${statusModal.action}d for ${statusModal.target.full_name} (logged to security audit).`
      );
      setStatusModal(null);
      setActionReason("");
      await loadDirectory();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Status change failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleResetPassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!resetPwUser) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiRequest<{ message: string }>(
        `/api/users/${resetPwUser.id}/reset-password`,
        {
          method: "POST",
          body: JSON.stringify({
            new_password: resetNewPassword,
            reason: actionReason.trim(),
          }),
        }
      );
      setNotice(res.message);
      setResetPwUser(null);
      setActionReason("");
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Password reset failed.");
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
              {caps.can_manage_users ? "IT & HR Account Management" : `${currentUser.department_name} Roster`}
            </p>
            <h1 className="font-display text-2xl font-extrabold text-[#171717] mt-0.5">
              {caps.can_manage_users ? "User Management Portal" : `${currentUser.department_name} Team Directory`}
            </h1>
            <p className="text-sm text-neutral-500 mt-1">
              {caps.can_run_security_ops
                ? "Security access controls: provision accounts, unlock accounts, reset passwords & revoke sessions (profile/contract edits are HR-only)."
                : caps.can_edit_users
                ? "Onboard & offboard Surge staff, edit employee details, roles & contracted weekly capacity baselines."
                : "Read-only roster scoped to your department."}
            </p>
          </div>
        </div>

        {caps.can_manage_users && (
          <button
            type="button"
            onClick={() => setShowCreateModal(true)}
            className="inline-flex items-center gap-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-sm font-semibold px-5 py-2.5 transition-colors cursor-pointer shrink-0"
          >
            <UserPlus className="w-4 h-4" />
            Provision User
          </button>
        )}
      </div>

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

      {/* Department Filter Pills (for org-wide viewers) */}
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

      {/* Search & Filter Toolbar */}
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

      {/* Directory Table */}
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
                        <div className="font-semibold text-[#171717] flex items-center gap-2">
                          {u.full_name}
                          {u.active_pm_elevations.length > 0 && (
                            <span
                              title={u.active_pm_elevations
                                .map((e) => `${e.project_scope_code}: ${e.project_scope_name}`)
                                .join(", ")}
                              className="inline-flex items-center gap-1 rounded-full bg-[#E91D27]/10 text-[#E91D27] text-[10px] font-bold px-2 py-0.5"
                            >
                              <Award className="w-3 h-3" />
                              PM
                            </span>
                          )}
                        </div>
                        <div className="text-xs text-neutral-500">{u.email}</div>
                        {u.job_title && (
                          <div className="text-[11px] text-neutral-400 mt-0.5">{u.job_title}</div>
                        )}
                      </td>

                      <td className="py-3.5 px-4">
                        <div className="font-semibold text-xs text-[#171717]">{u.department_name}</div>
                        <span
                          className={`inline-block mt-1 text-[10px] font-bold uppercase tracking-wider px-2 py-0.5 rounded-full ${
                            u.role === "leadership"
                              ? "bg-[#171717] text-white"
                              : u.role === "manager"
                              ? "bg-amber-100 text-amber-900"
                              : "bg-neutral-100 text-neutral-600"
                          }`}
                        >
                          {u.role}
                        </span>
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
                      </td>

                      {caps.can_manage_users && (
                        <td className="py-3.5 px-5 text-right">
                          <div className="inline-flex items-center gap-1">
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

                            {caps.can_run_security_ops && u.is_locked && (
                              <button
                                type="button"
                                onClick={() => setStatusModal({ target: u, action: "unlock" })}
                                title="IT Unlock account"
                                className="p-1.5 rounded-lg text-amber-600 hover:bg-amber-50 transition cursor-pointer"
                              >
                                <Unlock className="w-4 h-4" />
                              </button>
                            )}

                            {caps.can_run_security_ops && (
                              <>
                                <button
                                  type="button"
                                  onClick={() => {
                                    setResetPwUser(u);
                                    setActionReason("");
                                  }}
                                  title="IT Reset password"
                                  className="p-1.5 rounded-lg text-neutral-500 hover:text-[#E91D27] hover:bg-red-50 transition cursor-pointer"
                                >
                                  <KeyRound className="w-4 h-4" />
                                </button>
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

                            {u.id !== currentUser.id && (
                              <button
                                type="button"
                                onClick={() => {
                                  setStatusModal({
                                    target: u,
                                    action: u.is_active ? "deactivate" : "activate",
                                  });
                                  setActionReason("");
                                }}
                                title={u.is_active ? "Deactivate account" : "Reactivate account"}
                                className={`p-1.5 rounded-lg transition cursor-pointer ${
                                  u.is_active
                                    ? "text-neutral-500 hover:text-red-600 hover:bg-red-50"
                                    : "text-emerald-600 hover:bg-emerald-50"
                                }`}
                              >
                                <Power className="w-4 h-4" />
                              </button>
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

      {/* Provision User Modal */}
      {showCreateModal && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 w-full max-w-lg p-6 shadow-xl">
            <div className="flex items-center justify-between mb-5">
              <h2 className="font-display text-lg font-bold text-[#171717]">
                Provision New Surge Account
              </h2>
              <button
                type="button"
                onClick={() => setShowCreateModal(false)}
                className="p-1 rounded-lg text-neutral-400 hover:text-[#171717] cursor-pointer"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <form onSubmit={handleCreateUser} className="space-y-3.5">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Full Name</label>
                  <input
                    required
                    value={createForm.full_name}
                    onChange={(e) => setCreateForm({ ...createForm, full_name: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Work Email</label>
                  <input
                    type="email"
                    required
                    value={createForm.email}
                    onChange={(e) => setCreateForm({ ...createForm, email: e.target.value })}
                    placeholder="name@surge.global"
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Department</label>
                  <select
                    value={createForm.department_code}
                    onChange={(e) => {
                      const dept = e.target.value as DepartmentCode;
                      setCreateForm({
                        ...createForm,
                        department_code: dept,
                        role: dept === "leadership" ? "leadership" : createForm.role === "leadership" ? "employee" : createForm.role,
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
                    value={createForm.role}
                    onChange={(e) => setCreateForm({ ...createForm, role: e.target.value as UserRole })}
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  >
                    {createForm.department_code === "leadership" ? (
                      <option value="leadership">Leadership</option>
                    ) : (
                      <>
                        <option value="employee">Employee</option>
                        <option value="manager">Department Manager</option>
                      </>
                    )}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Employment Type</label>
                  <select
                    value={createForm.employment_type}
                    onChange={(e) => {
                      const emp = e.target.value as EmploymentType;
                      setCreateForm({
                        ...createForm,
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
                    value={createForm.weekly_capacity_hours}
                    onChange={(e) =>
                      setCreateForm({ ...createForm, weekly_capacity_hours: Number(e.target.value) })
                    }
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm tabular-nums"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Job Title</label>
                  <input
                    value={createForm.job_title}
                    onChange={(e) => setCreateForm({ ...createForm, job_title: e.target.value })}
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
                    value={createForm.contract_end_date}
                    onChange={(e) =>
                      setCreateForm({ ...createForm, contract_end_date: e.target.value })
                    }
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-neutral-500 mb-1">
                  Initial Temporary Password
                </label>
                <input
                  type="text"
                  required
                  value={createForm.password}
                  onChange={(e) => setCreateForm({ ...createForm, password: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm font-mono"
                />
              </div>

              <div className="pt-2 flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setShowCreateModal(false)}
                  className="px-4 py-2 rounded-full text-sm font-semibold text-neutral-600 hover:bg-neutral-100 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="px-5 py-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-sm font-semibold transition cursor-pointer disabled:opacity-50"
                >
                  {busy ? "Creating..." : "Create Account"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Edit User Modal */}
      {editingUser && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 w-full max-w-lg p-6 shadow-xl">
            <div className="flex items-center justify-between mb-5">
              <h2 className="font-display text-lg font-bold text-[#171717]">
                Edit Account &amp; Contract — {editingUser.full_name}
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
                      setEditForm({
                        ...editForm,
                        department_code: dept,
                        role: dept === "leadership" ? "leadership" : editForm.role === "leadership" ? "employee" : editForm.role,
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
                        <option value="manager">Department Manager</option>
                      </>
                    )}
                  </select>
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">Employment Type</label>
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

      {/* Status Action Modal (Deactivate / Activate / IT Unlock with Required Audit Reason) */}
      {statusModal && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 w-full max-w-md p-6 shadow-xl">
            <h2 className="font-display text-lg font-bold text-[#171717] capitalize">
              {statusModal.action} Account — {statusModal.target.full_name}
            </h2>
            <p className="text-xs text-neutral-500 mt-1 mb-4">
              {statusModal.action === "deactivate"
                ? "Deactivating immediately kills all active JWT refresh sessions and revokes active PM elevations."
                : statusModal.action === "unlock"
                ? "Clears failed-login lockout so the user can authenticate immediately."
                : "Restores access for this user account."}
            </p>
            <form onSubmit={handleStatusSubmit} className="space-y-3">
              <div>
                <label className="block text-xs font-semibold text-neutral-500 mb-1">
                  Audit Reason (Required)
                </label>
                <input
                  required
                  minLength={3}
                  value={actionReason}
                  onChange={(e) => setActionReason(e.target.value)}
                  placeholder="Enter reason for security audit log..."
                  className="w-full px-3.5 py-2 rounded-xl border border-neutral-200 text-sm"
                />
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setStatusModal(null)}
                  className="px-4 py-2 rounded-full text-sm font-semibold text-neutral-600 hover:bg-neutral-100 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="px-5 py-2 rounded-full bg-[#E91D27] hover:bg-[#C8141E] text-white text-sm font-semibold capitalize cursor-pointer disabled:opacity-50"
                >
                  Confirm {statusModal.action}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* IT Administrative Password Reset Modal */}
      {resetPwUser && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 w-full max-w-md p-6 shadow-xl">
            <h2 className="font-display text-lg font-bold text-[#171717]">
              IT Password Reset — {resetPwUser.full_name}
            </h2>
            <p className="text-xs text-neutral-500 mt-1 mb-4">
              Resets password, clears lockouts, and immediately revokes all existing sessions.
            </p>
            <form onSubmit={handleResetPassword} className="space-y-3">
              <div>
                <label className="block text-xs font-semibold text-neutral-500 mb-1">
                  New Temporary Password
                </label>
                <input
                  required
                  value={resetNewPassword}
                  onChange={(e) => setResetNewPassword(e.target.value)}
                  className="w-full px-3.5 py-2 rounded-xl border border-neutral-200 text-sm font-mono"
                />
              </div>
              <div>
                <label className="block text-xs font-semibold text-neutral-500 mb-1">
                  IT Ticket / Audit Reason
                </label>
                <input
                  required
                  minLength={3}
                  value={actionReason}
                  onChange={(e) => setActionReason(e.target.value)}
                  placeholder="e.g. IT-402 user forgot credentials"
                  className="w-full px-3.5 py-2 rounded-xl border border-neutral-200 text-sm"
                />
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setResetPwUser(null)}
                  className="px-4 py-2 rounded-full text-sm font-semibold text-neutral-600 hover:bg-neutral-100 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="px-5 py-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-sm font-semibold cursor-pointer disabled:opacity-50"
                >
                  Reset Password
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
