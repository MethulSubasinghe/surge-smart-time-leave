import React, { useCallback, useEffect, useState } from "react";
import {
  Calendar,
  Check,
  CheckCircle2,
  GitBranch,
  KeyRound,
  Link2,
  PlugZap,
  RefreshCw,
  ShieldAlert,
  ShieldOff,
  Unlink,
  Wrench,
  X,
  XCircle,
} from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import type {
  ConnectionTestResult,
  OrgConnection,
  ResourceAccessRequest,
  WorktoolProvider,
} from "../../shared/types";

type SubTab = "connections" | "access_queue";

const PROVIDER_META: Record<
  WorktoolProvider,
  {
    title: string;
    subtitle: string;
    icon: React.ReactNode;
    badge: string;
    authHeading: string;
    authChecklist: string[];
    docsUrl: string;
    docsLabel: string;
  }
> = {
  jira: {
    title: "Jira Cloud Site",
    subtitle: "Connect Surge's Atlassian Jira Cloud site for project access & issue activity.",
    icon: <Wrench className="w-5 h-5" />,
    badge: "Atlassian REST v3",
    authHeading: "Required Jira Cloud Credentials & Permissions",
    authChecklist: [
      "Jira Cloud Site URL (https://<your-site>.atlassian.net)",
      "Atlassian admin/service email with Browse Projects & User lookup access",
      "Atlassian API Token generated from id.atlassian.com",
    ],
    docsUrl: "https://id.atlassian.com/manage-profile/security/api-tokens",
    docsLabel: "Generate Atlassian API Token",
  },
  github: {
    title: "GitHub Organization",
    subtitle: "Connect Surge's GitHub organization for repository access & commit/PR activity.",
    icon: <GitBranch className="w-5 h-5" />,
    badge: "GitHub REST API",
    authHeading: "Required GitHub Organization Scopes & Token",
    authChecklist: [
      "Organization URL slug (e.g. surge-demo-org)",
      "Classic PAT scopes: repo + admin:org (or read:org for discovery only)",
      "Or Fine-grained PAT on this org: Metadata (Read), Administration & Members (Read/Write)",
    ],
    docsUrl: "https://github.com/settings/tokens",
    docsLabel: "Create GitHub Token",
  },
  google_calendar: {
    title: "Google Calendar (Workspace)",
    subtitle: "Connect Surge's Google Workspace calendar for project calendars & meeting sync.",
    icon: <Calendar className="w-5 h-5" />,
    badge: "Google Calendar v3",
    authHeading: "Required Google Cloud / Workspace Authorizations",
    authChecklist: [
      "Workspace domain (e.g. surge.global) or dedicated Surge Calendar ID",
      "Google Calendar API enabled in Google Cloud Console",
      "OAuth scopes: calendar.readonly + calendar.events (or bearer access token)",
    ],
    docsUrl: "https://console.cloud.google.com/apis/credentials",
    docsLabel: "Open Google Cloud Credentials",
  },
  outlook_calendar: {
    title: "Microsoft Outlook / 365 Calendar",
    subtitle: "Connect Surge's Microsoft 365 / Entra tenant for Outlook calendar sharing & sync.",
    icon: <Calendar className="w-5 h-5" />,
    badge: "Microsoft Graph v1.0",
    authHeading: "Required Microsoft Entra / Graph Authorizations",
    authChecklist: [
      "Microsoft Entra Tenant ID (or 'common') & admin/mailbox email",
      "Azure App Registration Client ID + Client Secret (or Graph Bearer token)",
      "Graph API permissions: Calendars.ReadWrite + User.Read (admin consented)",
    ],
    docsUrl: "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade",
    docsLabel: "Open Microsoft Entra App Registrations",
  },
};

export const WorktoolsPage: React.FC = () => {
  const [subTab, setSubTab] = useState<SubTab>("connections");
  const [connections, setConnections] = useState<OrgConnection[]>([]);
  const [accessRequests, setAccessRequests] = useState<ResourceAccessRequest[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [busyProvider, setBusyProvider] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Configure modal
  const [editingConn, setEditingConn] = useState<OrgConnection | null>(null);
  const [form, setForm] = useState({
    display_name: "",
    base_url: "",
    organization_name: "",
    account_email: "",
    auth_mode: "api_token" as "api_token" | "oauth2" | "service_account",
    api_token: "",
    secondary_secret: "",
    default_project_key: "",
    calendar_filter_keyword: "surge",
  });

  // Review / Revoke modals
  const [reviewModal, setReviewModal] = useState<{
    req: ResourceAccessRequest;
    decision: "grant" | "reject";
  } | null>(null);
  const [revokeModal, setRevokeModal] = useState<ResourceAccessRequest | null>(null);
  const [reviewNote, setReviewNote] = useState("");

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const reqParams = new URLSearchParams();
      if (statusFilter) reqParams.set("status", statusFilter);
      const [conns, reqs] = await Promise.all([
        apiRequest<OrgConnection[]>("/api/integrations/org"),
        apiRequest<ResourceAccessRequest[]>(
          `/api/projects/resource-requests?${reqParams.toString()}`
        ),
      ]);
      setConnections(conns);
      setAccessRequests(reqs);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to load IT worktools.");
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const pendingAccessCount = accessRequests.filter((r) => r.status === "pending").length;

  const openConfigModal = (conn: OrgConnection) => {
    setEditingConn(conn);
    setForm({
      display_name: conn.display_name,
      base_url: conn.base_url || (conn.provider === "github" ? "https://api.github.com" : ""),
      organization_name: conn.organization_name,
      account_email: conn.account_email,
      auth_mode: conn.auth_mode,
      api_token: "",
      secondary_secret: "",
      default_project_key: String(conn.config_json?.default_project_key || ""),
      calendar_filter_keyword: String(conn.config_json?.calendar_filter_keyword || "surge"),
    });
  };

  const handleSaveConnection = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!editingConn) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<OrgConnection>(`/api/integrations/org/${editingConn.provider}`, {
        method: "PUT",
        body: JSON.stringify({
          ...form,
          api_token: form.api_token.trim() || null,
          secondary_secret: form.secondary_secret.trim() || null,
        }),
      });
      setNotice(
        `Saved encrypted ${PROVIDER_META[editingConn.provider].title} configuration. Click "Test Connection" to verify live API reachability.`
      );
      setEditingConn(null);
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to save integration.");
    } finally {
      setBusy(false);
    }
  };

  const handleTestConnection = async (provider: WorktoolProvider) => {
    setBusyProvider(provider);
    setError(null);
    setNotice(null);
    try {
      const res = await apiRequest<ConnectionTestResult>(`/api/integrations/org/${provider}/test`, {
        method: "POST",
      });
      if (res.reachable) {
        setNotice(res.message);
      } else {
        setError(res.message);
      }
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Connection test failed.");
    } finally {
      setBusyProvider(null);
    }
  };

  const handleDisconnect = async (provider: WorktoolProvider) => {
    setBusyProvider(provider);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<OrgConnection>(`/api/integrations/org/${provider}`, {
        method: "DELETE",
      });
      setNotice(`Disconnected ${PROVIDER_META[provider].title} and wiped stored encrypted tokens.`);
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to disconnect.");
    } finally {
      setBusyProvider(null);
    }
  };

  const handleReviewSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!reviewModal) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await apiRequest<ResourceAccessRequest>(
        `/api/projects/resource-requests/${reviewModal.req.id}/review`,
        {
          method: "POST",
          body: JSON.stringify({
            decision: reviewModal.decision,
            review_note: reviewNote.trim(),
          }),
        }
      );
      setNotice(
        reviewModal.decision === "grant"
          ? `Granted ${res.provider} access (${res.resource_identifier}) for ${res.target_user_name}. ${res.worktool_sync_detail}`
          : `Rejected resource access request for ${res.target_user_name}.`
      );
      setReviewModal(null);
      setReviewNote("");
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Review action failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleRevokeSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!revokeModal) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await apiRequest<ResourceAccessRequest>(
        `/api/projects/resource-requests/${revokeModal.id}/revoke`,
        {
          method: "POST",
          body: JSON.stringify({ reason: reviewNote.trim() }),
        }
      );
      setNotice(
        `Revoked ${revokeModal.provider} access (${revokeModal.resource_identifier}) for ${revokeModal.target_user_name}.`
      );
      setRevokeModal(null);
      setReviewNote("");
      await loadData();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Revoke failed.");
    } finally {
      setBusy(false);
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
              IT Infrastructure &amp; Worktool Access
            </p>
            <h1 className="font-display text-2xl font-extrabold text-[#171717] mt-0.5">
              Company Worktools &amp; Resource Access
            </h1>
            <p className="text-sm text-neutral-500 mt-1 max-w-2xl">
              Connect Surge&apos;s Jira Cloud site, GitHub organization, Google Calendar, and
              Microsoft Outlook / 365 Calendar with Fernet-encrypted credentials, and fulfill
              Project Manager resource access requests.
            </p>
          </div>
        </div>
      </div>

      {/* Sub-tabs */}
      <div className="inline-flex items-center rounded-full bg-white border border-neutral-200 p-1">
        <button
          type="button"
          onClick={() => setSubTab("connections")}
          className={`inline-flex items-center gap-2 rounded-full px-4 py-1.5 text-xs font-semibold transition cursor-pointer ${
            subTab === "connections"
              ? "bg-[#171717] text-white"
              : "text-neutral-600 hover:text-[#171717]"
          }`}
        >
          <Link2 className="w-3.5 h-3.5" />
          Company Worktools ({connections.length || 4})
        </button>
        <button
          type="button"
          onClick={() => setSubTab("access_queue")}
          className={`inline-flex items-center gap-2 rounded-full px-4 py-1.5 text-xs font-semibold transition cursor-pointer ${
            subTab === "access_queue"
              ? "bg-[#171717] text-white"
              : "text-neutral-600 hover:text-[#171717]"
          }`}
        >
          <KeyRound className="w-3.5 h-3.5" />
          PM &rarr; IT Resource Access Queue
          {pendingAccessCount > 0 && (
            <span className="rounded-full bg-[#E91D27] text-white text-[10px] font-bold px-2 py-0.5 tabular-nums">
              {pendingAccessCount} pending
            </span>
          )}
        </button>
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

      {/* ==================== CONNECTIONS TAB ==================== */}
      {subTab === "connections" && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
          {loading ? (
            <div className="md:col-span-2 bg-white rounded-2xl border border-neutral-200 p-10 text-center text-sm text-neutral-400">
              Loading company worktool connections...
            </div>
          ) : (
            connections.map((conn) => {
              const meta = PROVIDER_META[conn.provider];
              const discovered = Array.isArray(conn.config_json?.discovered_resources)
                ? (conn.config_json.discovered_resources as string[])
                : [];
              const isBusy = busyProvider === conn.provider;

              return (
                <div
                  key={conn.provider}
                  className="bg-white rounded-2xl border border-neutral-200/90 p-6 flex flex-col justify-between gap-5"
                >
                  <div className="space-y-4">
                    <div className="flex items-start justify-between gap-3">
                      <div className="w-11 h-11 rounded-xl bg-[#171717] text-white flex items-center justify-center shrink-0">
                        {meta.icon}
                      </div>
                      <span
                        className={`text-[10px] font-bold uppercase tracking-wider px-2.5 py-1 rounded-full ${
                          conn.status === "connected"
                            ? "bg-emerald-50 text-emerald-700"
                            : conn.status === "error"
                            ? "bg-red-100 text-red-700"
                            : "bg-neutral-100 text-neutral-500"
                        }`}
                      >
                        {conn.status}
                      </span>
                    </div>

                    <div>
                      <div className="text-[11px] font-semibold uppercase tracking-wider text-neutral-400">
                        {meta.badge}
                      </div>
                      <h2 className="font-display text-lg font-bold text-[#171717] mt-0.5">
                        {conn.display_name || meta.title}
                      </h2>
                      <p className="text-xs text-neutral-500 mt-1 leading-relaxed">
                        {meta.subtitle}
                      </p>
                    </div>

                    <div className="rounded-xl bg-[#FAFAFB] border border-neutral-200/80 p-3.5 space-y-1.5 text-xs">
                      <div className="flex justify-between gap-2">
                        <span className="text-neutral-500">
                          {conn.provider === "jira"
                            ? "Site URL"
                            : conn.provider === "github"
                            ? "Organization"
                            : conn.provider === "outlook_calendar"
                            ? "Entra Tenant"
                            : "Workspace / Cal"}
                        </span>
                        <span className="font-semibold text-[#171717] truncate">
                          {conn.provider === "jira"
                            ? conn.base_url || "Not configured"
                            : conn.provider === "github"
                            ? conn.organization_name || "Not configured"
                            : conn.provider === "outlook_calendar"
                            ? conn.organization_name || conn.base_url || "Not configured"
                            : conn.base_url || conn.organization_name || "Not configured"}
                        </span>
                      </div>
                      <div className="flex justify-between gap-2">
                        <span className="text-neutral-500">Encrypted Token</span>
                        <span className="font-mono text-neutral-700">
                          {conn.has_secret ? conn.secret_hint : "Not set"}
                        </span>
                      </div>
                      {conn.account_email && (
                        <div className="flex justify-between gap-2">
                          <span className="text-neutral-500">Admin Account</span>
                          <span className="text-neutral-700 truncate">{conn.account_email}</span>
                        </div>
                      )}
                      {conn.last_test_message && (
                        <p className="text-[11px] text-neutral-500 pt-1.5 border-t border-neutral-200/70 leading-snug">
                          {conn.last_test_message}
                        </p>
                      )}
                    </div>

                    {discovered.length > 0 && (
                      <div>
                        <div className="text-[10px] font-bold uppercase tracking-wider text-neutral-400 mb-1.5">
                          Discovered Resources
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          {discovered.slice(0, 5).map((item) => (
                            <span
                              key={item}
                              className="text-[11px] font-mono bg-neutral-100 text-neutral-700 px-2 py-0.5 rounded-md"
                            >
                              {item}
                            </span>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>

                  <div className="flex flex-wrap items-center gap-2 pt-3 border-t border-neutral-100">
                    <button
                      type="button"
                      onClick={() => openConfigModal(conn)}
                      className="inline-flex items-center gap-1.5 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-4 py-2 transition cursor-pointer"
                    >
                      <PlugZap className="w-3.5 h-3.5" />
                      {conn.status === "connected" ? "Update Config" : "Connect"}
                    </button>

                    {conn.has_secret && (
                      <>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleTestConnection(conn.provider)}
                          className="inline-flex items-center gap-1.5 rounded-full bg-white border border-neutral-200 hover:border-[#171717] text-neutral-700 text-xs font-semibold px-3.5 py-2 transition cursor-pointer disabled:opacity-50"
                        >
                          <RefreshCw className={`w-3.5 h-3.5 ${isBusy ? "animate-spin" : ""}`} />
                          Test
                        </button>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void handleDisconnect(conn.provider)}
                          title="Disconnect and wipe encrypted token"
                          className="p-2 rounded-full text-neutral-400 hover:text-red-600 hover:bg-red-50 transition cursor-pointer ml-auto"
                        >
                          <Unlink className="w-4 h-4" />
                        </button>
                      </>
                    )}
                  </div>
                </div>
              );
            })
          )}
        </div>
      )}

      {/* ==================== RESOURCE ACCESS QUEUE TAB ==================== */}
      {subTab === "access_queue" && (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="text-xs text-neutral-500">
              Project Managers request Jira, GitHub, or Calendar resource access for employees
              assigned to their projects. IT grants, rejects, or revokes access here.
            </p>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="px-3.5 py-1.5 rounded-full border border-neutral-200 bg-white text-xs font-semibold"
            >
              <option value="">All Statuses</option>
              <option value="pending">Pending IT Grant</option>
              <option value="granted">Granted</option>
              <option value="rejected">Rejected</option>
              <option value="revoked">Revoked</option>
            </select>
          </div>

          <div className="space-y-3">
            {accessRequests.length === 0 ? (
              <div className="bg-white rounded-2xl border border-neutral-200/90 p-10 text-center text-sm text-neutral-400">
                No project resource access requests found.
              </div>
            ) : (
              accessRequests.map((req) => (
                <div
                  key={req.id}
                  className="bg-white rounded-2xl border border-neutral-200/90 p-5 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4"
                >
                  <div className="space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-[11px] font-bold px-2 py-0.5 rounded-md bg-neutral-100 text-[#171717]">
                        {req.project_code}
                      </span>
                      <span className="text-[10px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full bg-[#171717] text-white">
                        {req.provider.replace("_", " ")}
                      </span>
                      <span className="text-[10px] font-bold uppercase tracking-wider px-2 py-0.5 rounded-full bg-neutral-100 text-neutral-700">
                        {req.access_level}
                      </span>
                      <span
                        className={`text-[10px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full ${
                          req.status === "pending"
                            ? "bg-amber-100 text-amber-900"
                            : req.status === "granted"
                            ? "bg-emerald-50 text-emerald-700"
                            : req.status === "rejected"
                            ? "bg-red-100 text-red-700"
                            : "bg-neutral-200 text-neutral-600"
                        }`}
                      >
                        {req.status === "pending" ? "Pending IT Grant" : req.status}
                      </span>
                    </div>

                    <div className="font-display text-base font-bold text-[#171717]">
                      {req.target_user_name}
                      <span className="ml-2 font-sans text-xs font-normal text-neutral-500">
                        {req.target_user_email}
                        {req.external_username ? ` • @${req.external_username}` : ""}
                      </span>
                    </div>

                    <div className="text-xs text-neutral-600">
                      Resource:{" "}
                      <code className="font-mono font-semibold text-[#E91D27] bg-[#E91D27]/[0.07] px-1.5 py-0.5 rounded">
                        {req.resource_identifier}
                      </code>{" "}
                      &bull; Requested by PM <strong>{req.requested_by_pm_name}</strong> (
                      {req.department_name})
                    </div>

                    <p className="text-xs text-neutral-500">
                      <strong className="text-neutral-700">Justification:</strong>{" "}
                      {req.justification}
                    </p>

                    {req.worktool_sync_detail && (
                      <p className="text-[11px] text-neutral-500">
                        <strong className="text-neutral-700">
                          Worktool Sync ({req.worktool_sync_status}):
                        </strong>{" "}
                        {req.worktool_sync_detail}
                      </p>
                    )}
                  </div>

                  <div className="flex items-center gap-2 shrink-0">
                    {req.status === "pending" && (
                      <>
                        <button
                          type="button"
                          onClick={() => {
                            setReviewModal({ req, decision: "grant" });
                            setReviewNote("");
                          }}
                          className="inline-flex items-center gap-1.5 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-4 py-2 transition cursor-pointer"
                        >
                          <Check className="w-3.5 h-3.5" />
                          Grant Access
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setReviewModal({ req, decision: "reject" });
                            setReviewNote("");
                          }}
                          className="inline-flex items-center gap-1.5 rounded-full border border-neutral-200 hover:border-red-300 hover:bg-red-50 hover:text-red-700 text-neutral-700 text-xs font-semibold px-4 py-2 transition cursor-pointer"
                        >
                          <XCircle className="w-3.5 h-3.5" />
                          Reject
                        </button>
                      </>
                    )}
                    {req.status === "granted" && (
                      <button
                        type="button"
                        onClick={() => {
                          setRevokeModal(req);
                          setReviewNote("");
                        }}
                        className="inline-flex items-center gap-1.5 rounded-full border border-red-200 hover:bg-red-50 text-red-700 text-xs font-semibold px-4 py-2 transition cursor-pointer"
                      >
                        <ShieldOff className="w-3.5 h-3.5" />
                        Revoke
                      </button>
                    )}
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      )}

      {/* ==================== CONFIGURE WORKTOOL MODAL ==================== */}
      {editingConn && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 w-full max-w-lg p-6 shadow-xl">
            <div className="flex items-center justify-between mb-3">
              <h2 className="font-display text-lg font-bold text-[#171717]">
                Connect {PROVIDER_META[editingConn.provider].title}
              </h2>
              <button
                type="button"
                onClick={() => setEditingConn(null)}
                className="p-1 rounded-lg text-neutral-400 hover:text-[#171717] cursor-pointer"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {/* Required Information & Authorization Scopes Checklist */}
            <div className="mb-4 rounded-xl bg-[#FAFAFB] border border-neutral-200/90 p-3.5 text-xs space-y-1.5">
              <div className="flex items-center justify-between gap-2">
                <span className="font-bold text-[#171717]">
                  {PROVIDER_META[editingConn.provider].authHeading}
                </span>
                <a
                  href={PROVIDER_META[editingConn.provider].docsUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="text-[11px] font-semibold text-[#E91D27] hover:underline shrink-0"
                >
                  {PROVIDER_META[editingConn.provider].docsLabel} &rarr;
                </a>
              </div>
              <ul className="list-disc pl-4 space-y-0.5 text-neutral-600">
                {PROVIDER_META[editingConn.provider].authChecklist.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </div>

            <form onSubmit={handleSaveConnection} className="space-y-3.5">
              <div>
                <label className="block text-xs font-semibold text-neutral-500 mb-1">
                  Display Name
                </label>
                <input
                  required
                  value={form.display_name}
                  onChange={(e) => setForm({ ...form, display_name: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                />
              </div>

              {editingConn.provider === "jira" && (
                <>
                  <div>
                    <label className="block text-xs font-semibold text-neutral-500 mb-1">
                      Jira Cloud Site URL
                    </label>
                    <input
                      required
                      type="url"
                      placeholder="https://surgeglobal.atlassian.net"
                      value={form.base_url}
                      onChange={(e) => setForm({ ...form, base_url: e.target.value })}
                      className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                    />
                  </div>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs font-semibold text-neutral-500 mb-1">
                        Atlassian Admin Email
                      </label>
                      <input
                        required
                        type="email"
                        placeholder="it-admin@surge.global"
                        value={form.account_email}
                        onChange={(e) => setForm({ ...form, account_email: e.target.value })}
                        className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-neutral-500 mb-1">
                        Default Project Key (Optional)
                      </label>
                      <input
                        placeholder="e.g. ATLAS"
                        value={form.default_project_key}
                        onChange={(e) => setForm({ ...form, default_project_key: e.target.value })}
                        className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm uppercase"
                      />
                    </div>
                  </div>
                </>
              )}

              {editingConn.provider === "github" && (
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">
                    GitHub Organization Name
                  </label>
                  <input
                    required
                    placeholder="e.g. surge-global"
                    value={form.organization_name}
                    onChange={(e) => setForm({ ...form, organization_name: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                  />
                </div>
              )}

              {editingConn.provider === "google_calendar" && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs font-semibold text-neutral-500 mb-1">
                      Workspace Domain
                    </label>
                    <input
                      required
                      placeholder="surge.global"
                      value={form.base_url}
                      onChange={(e) => setForm({ ...form, base_url: e.target.value })}
                      className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                    />
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-neutral-500 mb-1">
                      Calendar ID / Filter Keyword
                    </label>
                    <input
                      placeholder="primary"
                      value={form.organization_name}
                      onChange={(e) => setForm({ ...form, organization_name: e.target.value })}
                      className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                    />
                  </div>
                </div>
              )}

              {editingConn.provider === "outlook_calendar" && (
                <>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="block text-xs font-semibold text-neutral-500 mb-1">
                        Microsoft Entra Tenant ID
                      </label>
                      <input
                        required
                        placeholder="e.g. common or tenant GUID"
                        value={form.organization_name}
                        onChange={(e) => setForm({ ...form, organization_name: e.target.value })}
                        className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-neutral-500 mb-1">
                        Microsoft 365 Admin / Mailbox Email
                      </label>
                      <input
                        type="email"
                        placeholder="it-calendar@surge.global"
                        value={form.account_email}
                        onChange={(e) => setForm({ ...form, account_email: e.target.value })}
                        className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                      />
                    </div>
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-neutral-500 mb-1">
                      Authorization Mode
                    </label>
                    <select
                      value={form.auth_mode}
                      onChange={(e) =>
                        setForm({
                          ...form,
                          auth_mode: e.target.value as "api_token" | "oauth2" | "service_account",
                        })
                      }
                      className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm"
                    >
                      <option value="oauth2">Azure App OAuth (Client ID + Client Secret)</option>
                      <option value="api_token">Microsoft Graph Bearer Access Token</option>
                    </select>
                  </div>
                </>
              )}

              <div>
                <label className="block text-xs font-semibold text-neutral-500 mb-1">
                  {editingConn.provider === "jira"
                    ? "Atlassian API Token"
                    : editingConn.provider === "github"
                    ? "GitHub Organization Token (PAT)"
                    : editingConn.provider === "outlook_calendar"
                    ? form.auth_mode === "api_token"
                      ? "Microsoft Graph Bearer Access Token"
                      : "Azure App Client ID"
                    : "OAuth Client ID or Google Bearer Access Token"}{" "}
                  {editingConn.has_secret && (
                    <span className="font-normal text-neutral-400">
                      (leave blank to keep existing {editingConn.secret_hint})
                    </span>
                  )}
                </label>
                <input
                  type="password"
                  required={!editingConn.has_secret}
                  placeholder={editingConn.has_secret ? "••••••••••••" : "Paste credential here (stored Fernet-encrypted)"}
                  value={form.api_token}
                  onChange={(e) => setForm({ ...form, api_token: e.target.value })}
                  className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm font-mono"
                />
              </div>

              {(editingConn.provider === "google_calendar" ||
                editingConn.provider === "outlook_calendar") && (
                <div>
                  <label className="block text-xs font-semibold text-neutral-500 mb-1">
                    {editingConn.provider === "outlook_calendar"
                      ? "Azure App Client Secret (Optional if using Bearer token)"
                      : "Google OAuth Client Secret (Optional if using Bearer token)"}
                  </label>
                  <input
                    type="password"
                    placeholder="Stored encrypted at rest"
                    value={form.secondary_secret}
                    onChange={(e) => setForm({ ...form, secondary_secret: e.target.value })}
                    className="w-full px-3 py-2 rounded-xl border border-neutral-200 text-sm font-mono"
                  />
                </div>
              )}

              <div className="pt-2 flex justify-end gap-2">
                <button
                  type="button"
                  onClick={() => setEditingConn(null)}
                  className="px-4 py-2 rounded-full text-sm font-semibold text-neutral-600 hover:bg-neutral-100 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="px-5 py-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-sm font-semibold transition cursor-pointer disabled:opacity-50"
                >
                  {busy ? "Encrypting & Saving..." : "Save Connection"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ==================== IT GRANT / REJECT ACCESS MODAL ==================== */}
      {reviewModal && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 w-full max-w-md p-6 shadow-xl">
            <h2 className="font-display text-lg font-bold text-[#171717] capitalize">
              IT {reviewModal.decision} Resource Access
            </h2>
            <p className="text-xs text-neutral-500 mt-1 mb-4">
              {reviewModal.req.target_user_name} &bull;{" "}
              <strong>{reviewModal.req.provider.replace("_", " ")}</strong> (
              <code>{reviewModal.req.resource_identifier}</code>, {reviewModal.req.access_level}) on{" "}
              <strong>{reviewModal.req.project_code}</strong>.
            </p>
            <form onSubmit={handleReviewSubmit} className="space-y-3">
              <input
                required={reviewModal.decision === "reject"}
                minLength={reviewModal.decision === "reject" ? 3 : 0}
                value={reviewNote}
                onChange={(e) => setReviewNote(e.target.value)}
                placeholder={
                  reviewModal.decision === "grant"
                    ? "Optional IT ticket / fulfillment note..."
                    : "Required reason for rejecting access..."
                }
                className="w-full px-3.5 py-2 rounded-xl border border-neutral-200 text-sm"
              />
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
                    reviewModal.decision === "grant"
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

      {/* ==================== IT REVOKE ACCESS MODAL ==================== */}
      {revokeModal && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-2xl border border-neutral-200 w-full max-w-md p-6 shadow-xl">
            <h2 className="font-display text-lg font-bold text-[#171717]">
              Revoke Resource Access
            </h2>
            <p className="text-xs text-neutral-500 mt-1 mb-4">
              Revoke <strong>{revokeModal.provider}</strong> ({revokeModal.resource_identifier}) for{" "}
              <strong>{revokeModal.target_user_name}</strong>.
            </p>
            <form onSubmit={handleRevokeSubmit} className="space-y-3">
              <input
                required
                minLength={3}
                value={reviewNote}
                onChange={(e) => setReviewNote(e.target.value)}
                placeholder="Required audit reason for revoking access..."
                className="w-full px-3.5 py-2 rounded-xl border border-neutral-200 text-sm"
              />
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setRevokeModal(null)}
                  className="px-4 py-2 rounded-full text-sm font-semibold text-neutral-600 hover:bg-neutral-100 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={busy}
                  className="px-5 py-2 rounded-full bg-red-600 hover:bg-red-700 text-white text-sm font-semibold cursor-pointer disabled:opacity-50"
                >
                  Revoke Access
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
