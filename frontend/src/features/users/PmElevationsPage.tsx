import React, { useCallback, useEffect, useState } from "react";
import { Award, CheckCircle2, Plus, ShieldAlert, Trash2 } from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import type { PmElevation, User } from "../../shared/types";
import { useAuth } from "../auth/AuthContext";

export const PmElevationsPage: React.FC = () => {
  const { user, refreshUser } = useAuth();
  const [elevations, setElevations] = useState<PmElevation[]>([]);
  const [deptEmployees, setDeptEmployees] = useState<User[]>([]);
  const [showAllHistory, setShowAllHistory] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  // Grant form state (Department Managers only)
  const [selectedUserId, setSelectedUserId] = useState("");
  const [scopeCode, setScopeCode] = useState("");
  const [scopeName, setScopeName] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await apiRequest<PmElevation[]>(
        `/api/pm-elevations?active_only=${!showAllHistory}`
      );
      setElevations(list);

      if (user?.capabilities.can_grant_pm_elevation) {
        const staff = await apiRequest<User[]>(
          `/api/users?department_code=${user.department_code}&role=employee&is_active=true`
        );
        setDeptEmployees(staff);
        if (staff.length > 0 && !selectedUserId) {
          setSelectedUserId(staff[0].id);
        }
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to load PM elevations.");
    } finally {
      setLoading(false);
    }
  }, [showAllHistory, user?.capabilities.can_grant_pm_elevation, user?.department_code, selectedUserId]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  if (!user) return null;
  const isManager = user.capabilities.can_grant_pm_elevation;

  const handleGrant = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccess(null);
    setSubmitting(true);
    try {
      await apiRequest<PmElevation>("/api/pm-elevations", {
        method: "POST",
        body: JSON.stringify({
          user_id: selectedUserId,
          project_scope_code: scopeCode.trim(),
          project_scope_name: scopeName.trim(),
        }),
      });
      setScopeCode("");
      setScopeName("");
      setSuccess("Project Manager elevation granted and logged to the security audit trail.");
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to grant PM elevation.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleRevoke = async (elevation: PmElevation) => {
    setError(null);
    setSuccess(null);
    try {
      await apiRequest<PmElevation>(`/api/pm-elevations/${elevation.id}`, {
        method: "DELETE",
      });
      setSuccess(`Revoked PM elevation for ${elevation.user_name} (${elevation.project_scope_code}).`);
      await loadData();
      await refreshUser();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to revoke elevation.");
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-4">
        <div className="flex items-start gap-3.5">
          <span className="w-1.5 self-stretch rounded-full bg-[#E91D27] shrink-0" />
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.14em] text-[#E91D27]">
              Department-Scoped Project Authority
            </p>
            <h1 className="font-display text-2xl font-extrabold text-[#171717] mt-0.5">
              Project Manager Elevations
            </h1>
            <p className="text-sm text-neutral-500 mt-1 max-w-2xl">
              Department Managers appoint employees within their own department as Project Managers
              for a specific project scope. Elevated PMs continue answering to their Department Manager.
            </p>
          </div>
        </div>

        <label className="inline-flex items-center gap-2 text-xs font-medium text-neutral-600 cursor-pointer select-none">
          <input
            type="checkbox"
            checked={showAllHistory}
            onChange={(e) => setShowAllHistory(e.target.checked)}
            className="rounded border-neutral-300 accent-[#E91D27]"
          />
          Include revoked history
        </label>
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 flex items-center gap-2">
          <ShieldAlert className="w-4 h-4 shrink-0" />
          {error}
        </div>
      )}
      {success && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          {success}
        </div>
      )}

      {/* Grant Form — Strictly Department Managers Only */}
      {isManager && (
        <div className="bg-white rounded-2xl border border-neutral-200/90 p-6">
          <div className="flex items-center gap-2 mb-4">
            <Award className="w-4 h-4 text-[#E91D27]" />
            <h2 className="font-display text-base font-bold text-[#171717]">
              Grant Project Manager Elevation ({user.department_name} Only)
            </h2>
          </div>

          <form onSubmit={handleGrant} className="grid grid-cols-1 md:grid-cols-12 gap-3.5 items-end">
            <div className="md:col-span-4">
              <label className="block text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-1.5">
                {user.department_name} Employee
              </label>
              <select
                required
                value={selectedUserId}
                onChange={(e) => setSelectedUserId(e.target.value)}
                className="w-full px-3.5 py-2.5 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm text-[#171717] focus:outline-none focus:border-[#171717]"
              >
                {deptEmployees.length === 0 ? (
                  <option value="">No active employees in department</option>
                ) : (
                  deptEmployees.map((emp) => (
                    <option key={emp.id} value={emp.id}>
                      {emp.full_name} ({emp.job_title || emp.email})
                    </option>
                  ))
                )}
              </select>
            </div>

            <div className="md:col-span-3">
              <label className="block text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-1.5">
                Project Code
              </label>
              <input
                type="text"
                required
                placeholder="e.g. SRG-AI01"
                value={scopeCode}
                onChange={(e) => setScopeCode(e.target.value)}
                className="w-full px-3.5 py-2.5 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm uppercase focus:outline-none focus:border-[#171717]"
              />
            </div>

            <div className="md:col-span-3">
              <label className="block text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-1.5">
                Project Scope Name
              </label>
              <input
                type="text"
                required
                placeholder="e.g. AI Assistant Delivery"
                value={scopeName}
                onChange={(e) => setScopeName(e.target.value)}
                className="w-full px-3.5 py-2.5 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm focus:outline-none focus:border-[#171717]"
              />
            </div>

            <div className="md:col-span-2">
              <button
                type="submit"
                disabled={submitting || !selectedUserId}
                className="w-full inline-flex items-center justify-center gap-1.5 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-sm font-semibold px-4 py-2.5 transition-colors disabled:opacity-50 cursor-pointer"
              >
                <Plus className="w-4 h-4" />
                Elevate
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Elevations Table */}
      <div className="bg-white rounded-2xl border border-neutral-200/90 overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left border-collapse">
            <thead>
              <tr className="border-b border-neutral-200 bg-[#FAFAFB] text-[11px] font-bold uppercase tracking-wider text-neutral-500">
                <th className="py-3.5 px-5">Elevated Employee</th>
                <th className="py-3.5 px-5">Department</th>
                <th className="py-3.5 px-5">Project Scope</th>
                <th className="py-3.5 px-5">Granted By (Manager)</th>
                <th className="py-3.5 px-5">Status</th>
                {isManager && <th className="py-3.5 px-5 text-right">Action</th>}
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-100 text-sm">
              {loading ? (
                <tr>
                  <td colSpan={6} className="py-10 text-center text-neutral-400">
                    Loading elevations...
                  </td>
                </tr>
              ) : elevations.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-10 text-center text-neutral-400">
                    No Project Manager elevations found.
                  </td>
                </tr>
              ) : (
                elevations.map((el) => (
                  <tr key={el.id} className="hover:bg-neutral-50/70 transition-colors">
                    <td className="py-3.5 px-5">
                      <div className="font-semibold text-[#171717]">{el.user_name}</div>
                      <div className="text-xs text-neutral-500">{el.user_email}</div>
                    </td>
                    <td className="py-3.5 px-5 text-xs font-semibold text-neutral-700">
                      {el.department_name}
                    </td>
                    <td className="py-3.5 px-5">
                      <span className="inline-block text-[11px] font-bold text-[#E91D27] bg-[#E91D27]/10 px-2 py-0.5 rounded-md mr-2">
                        {el.project_scope_code}
                      </span>
                      <span className="font-medium text-[#171717]">{el.project_scope_name}</span>
                    </td>
                    <td className="py-3.5 px-5 text-xs text-neutral-600">
                      {el.granted_by_manager_name}
                    </td>
                    <td className="py-3.5 px-5">
                      {el.is_active ? (
                        <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 text-emerald-700 text-xs font-semibold px-2.5 py-0.5">
                          Active PM Scope
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded-full bg-neutral-100 text-neutral-500 text-xs font-semibold px-2.5 py-0.5">
                          Revoked
                        </span>
                      )}
                    </td>
                    {isManager && (
                      <td className="py-3.5 px-5 text-right">
                        {el.is_active && el.department_code === user.department_code && (
                          <button
                            type="button"
                            onClick={() => void handleRevoke(el)}
                            className="inline-flex items-center gap-1 text-xs font-semibold text-red-600 hover:text-red-800 px-3 py-1.5 rounded-full hover:bg-red-50 transition cursor-pointer"
                          >
                            <Trash2 className="w-3.5 h-3.5" />
                            Revoke
                          </button>
                        )}
                      </td>
                    )}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
