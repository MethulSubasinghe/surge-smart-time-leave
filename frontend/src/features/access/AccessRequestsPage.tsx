import React, { useCallback, useEffect, useState } from "react";
import { KeyRound, X } from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { dateLabel } from "../../shared/dates";
import {
  RESOURCE_KIND_LABELS,
  type AccessRequest,
  type ExternalIdentity,
  type UnknownAccountCount,
  type User,
} from "../../shared/types";

type Decision = "approve" | "reject";

const HANDLE_LABELS: Partial<Record<AccessRequest["resource_kind"], string>> = {
  github_repo: "GitHub username",
  jira_project: "Jira account ID",
};

const TOOL_FOR_KIND: Partial<Record<AccessRequest["resource_kind"], string>> = {
  github_repo: "GitHub",
  jira_project: "Jira",
};

// An approved grant whose person has not linked their tool account yet.
const isWaitingToConnect = (r: AccessRequest) =>
  r.type === "grant" && r.status === "approved" && !r.account_linked && Boolean(TOOL_FOR_KIND[r.resource_kind]);

export const AccessTypeBadge: React.FC<{ type: AccessRequest["type"] }> = ({ type }) => (
  <span
    className={`inline-block rounded-full border font-semibold px-2.5 py-0.5 ${
      type === "revoke" ? "bg-red-50 border-red-200 text-red-700" : "bg-emerald-50 border-emerald-200 text-emerald-800"
    }`}
  >
    {type === "revoke" ? "Revoke" : "Grant"}
  </span>
);

const inputClass =
  "w-full rounded-xl border border-neutral-200 px-3 py-2 text-xs focus:outline-none focus:border-[#171717]";

export const AccessRequestsPage: React.FC = () => {
  const [requests, setRequests] = useState<AccessRequest[]>([]);
  const [waiting, setWaiting] = useState<AccessRequest[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [modal, setModal] = useState<{ request: AccessRequest; decision: Decision } | null>(null);
  const [note, setNote] = useState("");
  const [handle, setHandle] = useState("");
  const [email, setEmail] = useState("");

  // Returns the pending requests, or null when they could not be loaded.
  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [pending, approved] = await Promise.all([
        apiRequest<AccessRequest[]>("/api/access-requests?status=pending"),
        apiRequest<AccessRequest[]>("/api/access-requests?status=approved"),
      ]);
      setRequests(pending);
      setWaiting(approved.filter(isWaitingToConnect));
      return pending;
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to load access requests.");
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const revoking = modal?.request.type === "revoke";

  const openModal = async (request: AccessRequest, decision: Decision) => {
    if (busy) return;
    setBusy(true);
    setNotice(null);
    // What IT must do in the tool can have changed since the list was loaded.
    const pending = await loadData();
    setBusy(false);
    if (!pending) return; // the load error is shown
    const fresh = pending.find((r) => r.id === request.id);
    if (!fresh) {
      setError(`The request for ${request.target_user_name} on ${request.resource_ref} is no longer waiting. The list is now up to date.`);
      return;
    }
    setModal({ request: fresh, decision });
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
    setNotice(null);
    try {
      const reviewed = await apiRequest<AccessRequest>(`/api/access-requests/${modal.request.id}/review`, {
        method: "POST",
        body: JSON.stringify({
          decision: modal.decision,
          review_note: note.trim(),
          // Blank: already linked, or the person connects their own account after approval.
          handle: handle.trim() || undefined,
          email: email.trim() || undefined,
        }),
      });
      setNotice(
        `${revoking ? "Recorded the revoke of" : modal.decision === "approve" ? "Approved access to" : "Rejected access to"} ${modal.request.resource_ref} for ${modal.request.target_user_name}.` +
          (isWaitingToConnect(reviewed)
            ? ` Waiting for ${reviewed.target_user_name} to connect ${TOOL_FOR_KIND[reviewed.resource_kind]}.`
            : "")
      );
      setModal(null);
      await loadData();
    } catch (err) {
      if (err instanceof ApiError && (err.status === 403 || err.status === 409)) {
        const pending = await loadData(); // clears the error, so set it after
        // Still waiting, for example because the typed account is someone else's: keep the dialog and its text.
        const fresh = pending?.find((r) => r.id === modal.request.id);
        setModal(fresh ? { ...modal, request: fresh } : null);
      }
      setError(err instanceof ApiError ? err.detail : "Failed to review access request.");
    } finally {
      setBusy(false);
    }
  };

  const handleLabel = modal && !revoking ? HANDLE_LABELS[modal.request.resource_kind] : undefined;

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
            Grant the tool access that Project Managers requested, and revoke access that is no longer needed. This app
            only records your decision: you give or remove the access in GitHub, Jira or the other tool yourself.
          </p>
        </div>
      </div>

      {error && !modal && (
        <div role="alert" className="rounded-xl bg-red-50 border border-red-200 px-4 py-3 text-sm text-[#E91D27] flex items-center justify-between gap-3">
          <span>{error}</span>
          <button type="button" aria-label="Dismiss" onClick={() => setError(null)} className="cursor-pointer">
            <X className="w-4 h-4" />
          </button>
        </div>
      )}
      {notice && (
        <div role="status" className="rounded-xl bg-emerald-50 border border-emerald-200 px-4 py-3 text-sm text-emerald-800 flex items-center justify-between gap-3">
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
              <th className="px-4 py-3 font-semibold">Type</th>
              <th className="px-4 py-3 font-semibold">Project</th>
              <th className="px-4 py-3 font-semibold">Resource</th>
              <th className="px-4 py-3 font-semibold">Member</th>
              <th className="px-4 py-3 font-semibold">Requested by</th>
              <th className="px-4 py-3 font-semibold">Reason</th>
              <th className="px-4 py-3 font-semibold text-right">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {loading && requests.length === 0 ? (
              <tr>
                <td colSpan={7} className="px-4 py-6 text-center text-neutral-500">
                  Loading...
                </td>
              </tr>
            ) : requests.length === 0 ? (
              <tr>
                <td colSpan={7} className="px-4 py-6 text-center text-neutral-500">
                  No pending access requests.
                </td>
              </tr>
            ) : (
              requests.map((r) => (
                <tr key={r.id}>
                  <td className="px-4 py-3">
                    <AccessTypeBadge type={r.type} />
                  </td>
                  <td className="px-4 py-3 font-semibold text-[#171717]">{r.project_code}</td>
                  <td className="px-4 py-3">
                    <div className="font-mono font-semibold text-[#171717]">{r.resource_ref}</div>
                    <div className="text-neutral-500">{RESOURCE_KIND_LABELS[r.resource_kind]}</div>
                  </td>
                  <td className="px-4 py-3">
                    {r.target_user_name}
                    {r.expires_at && <div className="text-neutral-500">Access until {dateLabel(r.expires_at)}</div>}
                  </td>
                  <td className="px-4 py-3">{r.requested_by_name}</td>
                  <td className="px-4 py-3 text-neutral-600 min-w-64">
                    {r.type === "revoke" ? `${r.reason}.` : r.reason || "-"}
                    {r.manual_step && <div className="mt-1 text-[#171717]">{r.manual_step}</div>}
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex justify-end gap-2">
                      <button
                        type="button"
                        aria-disabled={busy}
                        onClick={() => void openModal(r, "approve")}
                        className="rounded-full bg-emerald-600 hover:bg-emerald-700 text-white font-semibold px-3 py-1 cursor-pointer"
                      >
                        Approve
                      </button>
                      {r.type === "grant" && (
                        <button
                          type="button"
                          aria-disabled={busy}
                          onClick={() => void openModal(r, "reject")}
                          className="rounded-full border border-neutral-200 hover:border-red-300 hover:text-[#E91D27] text-neutral-600 font-semibold px-3 py-1 cursor-pointer"
                        >
                          Reject
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {waiting.length > 0 && (
        <section aria-labelledby="waiting-connect-title" className="bg-white rounded-2xl border border-neutral-200/90">
          <div className="p-4 border-b border-neutral-200">
            <h2 id="waiting-connect-title" className="font-display text-base font-bold text-[#171717]">
              Waiting for people to connect
            </h2>
            <p className="text-xs text-neutral-500 mt-0.5">
              Approved access where the person has not connected their tool account yet. They were asked to.
            </p>
          </div>
          <ul className="divide-y divide-neutral-100">
            {waiting.map((r) => (
              <li key={r.id} className="px-4 py-3 text-xs flex flex-wrap items-center justify-between gap-2">
                <span>
                  <span className="font-semibold text-[#171717]">{r.project_code}</span> &bull;{" "}
                  <span className="font-mono">{r.resource_ref}</span>
                </span>
                <span className="rounded-full bg-amber-50 border border-amber-200 text-amber-800 font-semibold px-2.5 py-0.5">
                  Waiting for {r.target_user_name} to connect {TOOL_FOR_KIND[r.resource_kind]}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <UnknownAccountsPanel />
      <ToolAccountsPanel />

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
                {revoking ? "Revoke access" : modal.decision === "approve" ? "Grant access" : "Reject access"}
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
              {modal.request.reason && (
                <div className="text-neutral-600">
                  Reason: {modal.request.reason}
                  {revoking && "."}
                </div>
              )}
              {modal.request.manual_step && (
                <p className="pt-1 font-semibold text-[#171717]">{modal.request.manual_step}</p>
              )}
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
                      Optional. Leave blank: the person connects their own account.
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
                    <span className="block font-normal text-neutral-500 mt-1">
                      Only together with the {handleLabel} above.
                    </span>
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
                  {busy ? "Saving..." : revoking ? "Record revoke" : modal.decision === "approve" ? "Approve" : "Reject"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};

const SOURCE_LABELS: Record<string, string> = { github: "GitHub", jira: "Jira", calendar: "Calendar" };

// US17-07: events from tool accounts nobody recorded. Counts only; the events themselves are not kept.
const UnknownAccountsPanel: React.FC = () => {
  const [rows, setRows] = useState<UnknownAccountCount[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiRequest<UnknownAccountCount[]>("/api/integrations/unknown-accounts")
      .then(setRows)
      .catch((err) => setError(err instanceof ApiError ? err.detail : "Unable to load unknown account counts."));
  }, []);

  const total = (rows ?? []).reduce((sum, r) => sum + r.count, 0);
  return (
    <section aria-labelledby="unknown-accounts-title" className="bg-white rounded-2xl border border-neutral-200/90 overflow-x-auto">
      <div className="p-4 border-b border-neutral-200">
        <h2 id="unknown-accounts-title" className="font-display text-base font-bold text-[#171717]">
          Unknown accounts (last 30 days)
        </h2>
        <p className="text-xs text-neutral-500 mt-0.5">
          Events from GitHub or Jira accounts that are not linked to anyone. Only the daily count is kept.
          {rows && ` ${total} in total.`}
        </p>
      </div>
      {error ? (
        <div role="alert" className="p-4 text-xs text-[#E91D27]">{error}</div>
      ) : rows === null ? (
        <div className="p-4 text-xs text-neutral-500">Loading...</div>
      ) : rows.length === 0 ? (
        <div className="p-4 text-xs text-neutral-500">No events from unknown accounts.</div>
      ) : (
        <table className="w-full text-xs">
          <thead className="bg-[#F7F7F8] text-left text-[11px] uppercase tracking-wider text-neutral-500">
            <tr>
              <th className="px-4 py-2 font-semibold">Day</th>
              <th className="px-4 py-2 font-semibold">Source</th>
              <th className="px-4 py-2 font-semibold text-right">Events</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-neutral-100">
            {rows.map((r) => (
              <tr key={`${r.day}-${r.source}`}>
                <td className="px-4 py-2 tabular-nums">{r.day}</td>
                <td className="px-4 py-2">{SOURCE_LABELS[r.source] ?? r.source}</td>
                <td className="px-4 py-2 text-right tabular-nums font-semibold">{r.count}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
};

// US30: IT looks up a person's recorded tool accounts and corrects a handle or email.
const ToolAccountsPanel: React.FC = () => {
  const [users, setUsers] = useState<User[]>([]);
  const [userId, setUserId] = useState("");
  const [accounts, setAccounts] = useState<ExternalIdentity[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [editing, setEditing] = useState<ExternalIdentity | null>(null);
  const [handle, setHandle] = useState("");
  const [email, setEmail] = useState("");
  const [dialogError, setDialogError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    apiRequest<User[]>("/api/users")
      .then(setUsers)
      .catch((err) => setError(err instanceof ApiError ? err.detail : "Unable to load people."));
  }, []);

  // isLive drops a response that lands after the user picked another person.
  const loadAccounts = useCallback(async (isLive: () => boolean = () => true) => {
    setError(null);
    setNotice(null);
    if (!userId) {
      setAccounts(null);
      return;
    }
    try {
      const data = await apiRequest<ExternalIdentity[]>(`/api/external-identities?user_id=${encodeURIComponent(userId)}`);
      if (isLive()) setAccounts(data);
    } catch (err) {
      if (!isLive()) return;
      setAccounts(null);
      setError(err instanceof ApiError ? err.detail : "Unable to load tool accounts.");
    }
  }, [userId]);

  useEffect(() => {
    let live = true;
    void loadAccounts(() => live);
    return () => {
      live = false;
    };
  }, [loadAccounts]);

  const openEdit = (a: ExternalIdentity) => {
    setEditing(a);
    setHandle(a.handle);
    setEmail(a.email ?? "");
    setDialogError(null);
    setNotice(null);
  };

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editing) return;
    setBusy(true);
    setDialogError(null);
    try {
      const saved = await apiRequest<ExternalIdentity>(`/api/external-identities/${editing.id}`, {
        method: "PATCH",
        body: JSON.stringify({ handle: handle.trim() || undefined, email: email.trim() || undefined }),
      });
      setEditing(null);
      await loadAccounts(); // clears the notice, so set it after
      setNotice(`Saved the ${SOURCE_LABELS[saved.provider]} account '${saved.handle}'.`);
    } catch (err) {
      setDialogError(err instanceof ApiError ? err.detail : "Failed to save the tool account.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-labelledby="tool-accounts-title" className="bg-white rounded-2xl border border-neutral-200/90 overflow-x-auto">
      <div className="p-4 border-b border-neutral-200 flex flex-col sm:flex-row sm:items-end sm:justify-between gap-3">
        <div>
          <h2 id="tool-accounts-title" className="font-display text-base font-bold text-[#171717]">Tool accounts</h2>
          <p className="text-xs text-neutral-500 mt-0.5">
            The GitHub and Jira accounts recorded for a person. Correct a handle or email that was entered wrongly.
          </p>
        </div>
        <label className="block text-xs font-semibold text-neutral-700 sm:w-72">
          Person
          <select
            value={userId}
            onChange={(e) => setUserId(e.target.value)}
            className={`${inputClass} mt-1 font-normal bg-white`}
          >
            <option value="">Choose a person</option>
            {users.map((u) => (
              <option key={u.id} value={u.id}>
                {u.full_name} ({u.email})
              </option>
            ))}
          </select>
        </label>
      </div>
      {error && <div role="alert" className="p-4 text-xs text-[#E91D27]">{error}</div>}
      {notice && <div className="px-4 pt-4 text-xs text-emerald-800">{notice}</div>}
      {accounts && (
        accounts.length === 0 ? (
          <div className="p-4 text-xs text-neutral-500">No tool accounts recorded for this person.</div>
        ) : (
          <table className="w-full text-xs">
            <thead className="bg-[#F7F7F8] text-left text-[11px] uppercase tracking-wider text-neutral-500">
              <tr>
                <th className="px-4 py-2 font-semibold">Tool</th>
                <th className="px-4 py-2 font-semibold">Account</th>
                <th className="px-4 py-2 font-semibold">Email</th>
                <th className="px-4 py-2 font-semibold">Status</th>
                <th className="px-4 py-2 font-semibold text-right">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-neutral-100">
              {accounts.map((a) => (
                <tr key={a.id}>
                  <td className="px-4 py-2">{SOURCE_LABELS[a.provider]}</td>
                  <td className="px-4 py-2 font-mono">{a.handle}</td>
                  <td className="px-4 py-2">{a.email ?? "-"}</td>
                  <td className="px-4 py-2 capitalize">{a.status}</td>
                  <td className="px-4 py-2 text-right">
                    {a.status === "linked" && (
                      <button
                        type="button"
                        onClick={() => openEdit(a)}
                        className="rounded-full border border-neutral-200 px-3 py-1 font-semibold text-neutral-600 hover:border-[#171717] hover:text-[#171717] cursor-pointer"
                      >
                        Edit
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )
      )}

      {editing && (
        <div className="fixed inset-0 z-50 bg-black/40 backdrop-blur-xs flex items-center justify-center p-4">
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="edit-tool-account-title"
            onKeyDown={(e) => e.key === "Escape" && setEditing(null)}
            className="bg-white rounded-2xl border border-neutral-200 max-w-md w-full p-6 shadow-xl"
          >
            <div className="flex items-center justify-between mb-3">
              <h2 id="edit-tool-account-title" className="font-display text-lg font-bold text-[#171717]">
                Correct {SOURCE_LABELS[editing.provider]} account
              </h2>
              <button
                type="button"
                aria-label="Close"
                onClick={() => setEditing(null)}
                className="p-1.5 rounded-full hover:bg-neutral-100 cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            {dialogError && (
              <div role="alert" className="rounded-xl bg-red-50 border border-red-200 p-3 text-xs text-[#E91D27] mb-4">
                {dialogError}
              </div>
            )}
            <form onSubmit={save} className="space-y-4">
              <label className="block text-xs font-semibold text-neutral-700">
                {HANDLE_LABELS[editing.provider === "github" ? "github_repo" : "jira_project"]}
                <input
                  type="text"
                  autoFocus
                  maxLength={255}
                  value={handle}
                  onChange={(e) => setHandle(e.target.value)}
                  className={`${inputClass} mt-1 font-normal font-mono`}
                />
                <span className="block font-normal text-neutral-500 mt-1">Leave blank to keep the current value</span>
              </label>
              <label className="block text-xs font-semibold text-neutral-700">
                Commit email (optional)
                <input
                  type="email"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className={`${inputClass} mt-1 font-normal`}
                />
                <span className="block font-normal text-neutral-500 mt-1">Leave blank to keep the current value</span>
              </label>
              <div className="flex items-center justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setEditing(null)}
                  className="rounded-full border border-neutral-200 px-4 py-2 text-xs font-semibold text-neutral-600 hover:bg-neutral-50 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  // blank keeps the current value, so blank counts as unchanged
                  disabled={
                    busy ||
                    ((!handle.trim() || handle.trim() === editing.handle) &&
                      (!email.trim() || email.trim() === (editing.email ?? "")))
                  }
                  className="rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-5 py-2 transition cursor-pointer disabled:opacity-50"
                >
                  {busy ? "Saving..." : "Save"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </section>
  );
};
