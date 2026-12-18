import React, { useCallback, useEffect, useState } from "react";
import { KeyRound, X } from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { RESOURCE_KIND_LABELS, type AccessRequest } from "../../shared/types";

type Decision = "approve" | "reject";

const HANDLE_LABELS: Partial<Record<AccessRequest["resource_kind"], string>> = {
  github_repo: "GitHub username",
  jira_project: "Jira account ID",
};

const inputClass =
  "w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs focus:outline-none focus:border-[#171717]";

export const AccessRequestsPage: React.FC = () => {
  const [requests, setRequests] = useState<AccessRequest[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [modal, setModal] = useState<{ request: AccessRequest; decision: Decision } | null>(null);
  const [note, setNote] = useState("");
  const [handle, setHandle] = useState("");
  const [email, setEmail] = useState("");

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setRequests(await apiRequest<AccessRequest[]>("/api/access-requests?status=pending"));
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to load access requests.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const openModal = (request: AccessRequest, decision: Decision) => {
    setModal({ request, decision });
    setNote("");
    setHandle("");
    setEmail("");
    setError(null);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!modal) return;
    setBusy(true);
    setError(null);
    try {
      await apiRequest<AccessRequest>(`/api/access-requests/${modal.request.id}/review`, {
        method: "POST",
        body: JSON.stringify({
          decision: modal.decision,
          review_note: note.trim(),
          // Blank means "already linked"; the backend returns 400 if a handle is still needed.
          handle: handle.trim() || undefined,
          email: email.trim() || undefined,
        }),
      });
      setNotice(
        `${modal.decision === "approve" ? "Approved" : "Rejected"} access to ${modal.request.resource_ref} for ${modal.request.target_user_name}.`
      );
      setModal(null);
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to review access request.");
    } finally {
      setBusy(false);
    }
  };

  const handleLabel = modal ? HANDLE_LABELS[modal.request.resource_kind] : undefined;

  return (
    <div className="space-y-6">
      <div className="bg-white rounded-2xl border border-neutral-200/90 p-6 sm:p-7 flex items-start gap-4">
        <span className="w-1.5 self-stretch rounded-full bg-[#E91D27] shrink-0" />
        <div>
          <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-[0.14em] text-[#E91D27] mb-1">
            <KeyRound className="w-3.5 h-3.5" />
            IT
          </div>
          <h1 className="font-display text-2xl font-extrabold text-[#171717]">Access requests</h1>
          <p className="text-sm text-neutral-500 mt-1 max-w-2xl">
            Approve or reject tool access that Project Managers requested for their project members.
          </p>
        </div>
      </div>

      {error && (
        <div className="rounded-xl bg-red-50 border border-red-200 px-4 py-3 text-sm text-[#E91D27] flex items-center justify-between gap-3">
          <span>{error}</span>
          <button type="button" aria-label="Dismiss" onClick={() => setError(null)} className="cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}
      {notice && (
        <div className="rounded-xl bg-emerald-50 border border-emerald-200 px-4 py-3 text-sm text-emerald-800 flex items-center justify-between gap-3">
          <span>{notice}</span>
          <button type="button" aria-label="Dismiss" onClick={() => setNotice(null)} className="cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      <div className="bg-white rounded-2xl border border-neutral-200/90 overflow-x-auto">
        <table className="w-full text-xs">
          <thead className="bg-[#F7F7F8] text-left text-[11px] uppercase tracking-wider text-neutral-500">
            <tr>
              <th className="px-4 py-3 font-semibold">Project</th>
              <th className="px-4 py-3 font-semibold">Resource</th>
              <th className="px-4 py-3 font-semibold">Member</th>
              <th className="px-4 py-3 font-semibold">Requested by</th>
              <th className="px-4 py-3 font-semibold">Reason</th>
              <th className="px-4 py-3 font-semibold text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {loading ? (
              <tr>
                <td colSpan={6} className="px-4 py-6 text-center text-neutral-500">
                  Loading...
                </td>
              </tr>
            ) : requests.length === 0 ? (
              <tr>
                <td colSpan={6} className="px-4 py-6 text-center text-neutral-500">
                  No pending access requests.
                </td>
              </tr>
            ) : (
              requests.map((r) => (
                <tr key={r.id}>
                  <td className="px-4 py-3 font-semibold text-[#171717]">{r.project_code}</td>
                  <td className="px-4 py-3">
                    <div className="font-mono font-semibold text-[#171717]">{r.resource_ref}</div>
                    <div className="text-neutral-500">{RESOURCE_KIND_LABELS[r.resource_kind]}</div>
                  </td>
                  <td className="px-4 py-3">{r.target_user_name}</td>
                  <td className="px-4 py-3">{r.requested_by_name}</td>
                  <td className="px-4 py-3 text-neutral-600">{r.reason || "-"}</td>
                  <td className="px-4 py-3">
                    <div className="flex justify-end gap-2">
                      <button
                        type="button"
                        onClick={() => openModal(r, "approve")}
                        className="rounded-full bg-emerald-600 hover:bg-emerald-700 text-white font-semibold px-3 py-1 cursor-pointer"
                      >
                        Approve
                      </button>
                      <button
                        type="button"
                        onClick={() => openModal(r, "reject")}
                        className="rounded-full border border-neutral-200 hover:border-red-300 hover:text-[#E91D27] text-neutral-600 font-semibold px-3 py-1 cursor-pointer"
                      >
                        Reject
                      </button>
                    </div>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {modal && (
        <div className="fixed inset-0 z-50 bg-black/40 backdrop-blur-xs flex items-center justify-center p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="review-access-title"
            onKeyDown={(e) => e.key === "Escape" && setModal(null)}
            className="bg-white rounded-2xl border border-neutral-200 max-w-md w-full p-6 shadow-xl"
          >
            <div className="flex items-center justify-between mb-3">
              <h2 id="review-access-title" className="font-display text-lg font-bold text-[#171717]">
                {modal.decision === "approve" ? "Approve access" : "Reject access"}
              </h2>
              <button
                type="button"
                aria-label="Close"
                onClick={() => setModal(null)}
                className="p-1.5 rounded-full hover:bg-neutral-100 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="rounded-xl bg-[#F7F7F8] border border-neutral-200 p-3.5 text-xs space-y-1 mb-4">
              <div className="font-bold text-[#171717]">
                {modal.request.target_user_name} &rarr;{" "}
                <span className="font-mono">{modal.request.resource_ref}</span>
              </div>
              <div className="text-neutral-600">
                {RESOURCE_KIND_LABELS[modal.request.resource_kind]} &bull; {modal.request.project_code} &bull;
                Requested by {modal.request.requested_by_name}
              </div>
            </div>

            {error && (
              <div role="alert" className="rounded-xl bg-red-50 border border-red-200 p-3 text-xs text-[#E91D27] mb-4">
                {error}
              </div>
            )}

            <form onSubmit={handleSubmit} className="space-y-4">
              {modal.decision === "approve" && handleLabel && (
                <>
                  <label className="block text-xs font-semibold text-neutral-700">
                    {handleLabel}
                    <input
                      type="text"
                      autoFocus
                      maxLength={255}
                      value={handle}
                      onChange={(e) => setHandle(e.target.value)}
                      className={`${inputClass} mt-1 font-normal font-mono`}
                    />
                    <span className="block font-normal text-neutral-500 mt-1">
                      Needed the first time this person gets access to this tool.
                    </span>
                  </label>
                  <label className="block text-xs font-semibold text-neutral-700">
                    Commit email (optional)
                    <input
                      type="email"
                      value={email}
                      onChange={(e) => setEmail(e.target.value)}
                      className={`${inputClass} mt-1 font-normal`}
                    />
                  </label>
                </>
              )}
              <label className="block text-xs font-semibold text-neutral-700">
                Note {modal.decision === "reject" ? "(required)" : "(optional)"}
                <textarea
                  rows={3}
                  autoFocus={!(modal.decision === "approve" && handleLabel)}
                  required={modal.decision === "reject"}
                  maxLength={500}
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  className={`${inputClass} mt-1 font-normal`}
                />
              </label>

              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setModal(null)}
                  className="rounded-full border border-neutral-200 px-4 py-2 text-xs font-semibold text-neutral-600 hover:bg-neutral-50 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className={`rounded-full text-white text-xs font-semibold px-5 py-2 transition cursor-pointer disabled:opacity-50 ${
                    modal.decision === "approve"
                      ? "bg-emerald-600 hover:bg-emerald-700"
                      : "bg-[#E91D27] hover:bg-red-700"
                  }`}
                >
                  {busy ? "Saving..." : modal.decision === "approve" ? "Approve" : "Reject"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
