import React, { useCallback, useEffect, useState } from "react";
import {
  Calendar,
  CheckCircle2,
  EyeOff,
  Laptop,
  Link2,
  LogOut,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Trash2,
  Unlink,
} from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import {
  EMPLOYMENT_DEFAULTS,
  ROLE_LABELS,
  type PrivacySettings,
  type SessionInfo,
  type UserCalendarConnection,
  type WorktoolProvider,
} from "../../shared/types";
import { useAuth } from "../auth/AuthContext";

export const AccountSecurityPage: React.FC = () => {
  const { user, refreshUser, logoutAll } = useAuth();
  const [sessions, setSessions] = useState<SessionInfo[]>([]);
  const [calendars, setCalendars] = useState<UserCalendarConnection[]>([]);
  const [calendarBusy, setCalendarBusy] = useState<string | null>(null);
  const [privacy, setPrivacy] = useState<PrivacySettings | null>(user?.privacy ?? null);
  const [savingPrivacy, setSavingPrivacy] = useState(false);

  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadSessions = useCallback(async () => {
    try {
      const list = await apiRequest<SessionInfo[]>("/api/auth/me/sessions");
      setSessions(list);
    } catch {
      setSessions([]);
    }
  }, []);

  const loadCalendars = useCallback(async () => {
    try {
      const list = await apiRequest<UserCalendarConnection[]>("/api/integrations/calendars/me");
      setCalendars(list);
    } catch {
      setCalendars([]);
    }
  }, []);

  useEffect(() => {
    void loadSessions();
    void loadCalendars();
    if (user?.privacy) {
      setPrivacy(user.privacy);
    }
    const params = new URLSearchParams(window.location.search);
    const calErr = params.get("calendar_error");
    const calConn = params.get("calendar_connected");
    const calMsg = params.get("calendar_msg");
    if (calErr) {
      setError(calErr);
      window.history.replaceState({}, document.title, window.location.pathname);
    } else if (calConn) {
      setMessage(calMsg || "Work calendar connected.");
      window.history.replaceState({}, document.title, window.location.pathname);
    }
  }, [loadSessions, loadCalendars, user?.privacy]);

  const handleConnectCalendar = async (provider: WorktoolProvider) => {
    setCalendarBusy(provider);
    setError(null);
    setMessage(null);
    try {
      const res = await apiRequest<{ authorization_url: string }>(
        `/api/integrations/calendars/${provider}/connect`
      );
      window.location.href = res.authorization_url;
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to start calendar connection.");
      setCalendarBusy(null);
    }
  };

  const handleVerifyCalendar = async (provider: WorktoolProvider) => {
    setCalendarBusy(provider);
    setError(null);
    setMessage(null);
    try {
      const updated = await apiRequest<UserCalendarConnection>(
        `/api/integrations/calendars/${provider}/verify`,
        { method: "POST" }
      );
      setMessage(updated.last_sync_message || "Calendar verified.");
      await loadCalendars();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to verify calendar.");
    } finally {
      setCalendarBusy(null);
    }
  };

  const handleDisconnectCalendar = async (provider: WorktoolProvider) => {
    setCalendarBusy(provider);
    setError(null);
    setMessage(null);
    try {
      await apiRequest<UserCalendarConnection>(`/api/integrations/calendars/${provider}`, {
        method: "DELETE",
      });
      setMessage("Calendar disconnected.");
      await loadCalendars();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to disconnect calendar.");
    } finally {
      setCalendarBusy(null);
    }
  };

  if (!user) return null;

  const handleTogglePrivacy = async (key: keyof PrivacySettings, value: boolean) => {
    if (!privacy) return;
    setError(null);
    setMessage(null);
    setSavingPrivacy(true);
    try {
      const updated = await apiRequest<PrivacySettings>("/api/auth/me/privacy", {
        method: "PUT",
        body: JSON.stringify({ [key]: value }),
      });
      setPrivacy(updated);
      await refreshUser();
      setMessage("Privacy preferences saved.");
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to update privacy setting.");
    } finally {
      setSavingPrivacy(false);
    }
  };

  const handleRevokeSession = async (sessionId: string) => {
    setError(null);
    setMessage(null);
    try {
      await apiRequest(`/api/auth/me/sessions/${sessionId}`, { method: "DELETE" });
      setMessage("Session revoked.");
      await loadSessions();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to revoke session.");
    }
  };

  const empMeta = EMPLOYMENT_DEFAULTS[user.employment_type];

  return (
    <div className="space-y-6">
      <div className="flex items-start gap-3.5">
        <span className="w-1.5 self-stretch rounded-full bg-[#E91D27] shrink-0" />
        <div>
          <p className="text-xs font-bold uppercase tracking-[0.14em] text-[#E91D27]">
            Personal Security &amp; Consent
          </p>
          <h1 className="font-display text-2xl font-extrabold text-[#171717] mt-0.5">
            Account, Privacy &amp; Active Sessions
          </h1>
          <p className="text-sm text-neutral-500 mt-1">
            Control what work tools may suggest timesheet entries, review your Google SSO identity, and manage signed-in devices.
          </p>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 flex items-center gap-2">
          <ShieldAlert className="w-4 h-4 shrink-0" />
          {error}
        </div>
      )}
      {message && (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          {message}
        </div>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Left Column: Contract Info + Privacy Controls */}
        <div className="lg:col-span-7 space-y-6">
          {/* Identity & Contract Card */}
          <div className="bg-white rounded-2xl border border-neutral-200/90 p-6">
            <h2 className="font-display text-base font-bold text-[#171717] mb-4">
              Employment &amp; Reporting Profile
            </h2>
            <dl className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-sm">
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wider text-neutral-400">
                  Full Name
                </dt>
                <dd className="font-semibold text-[#171717] mt-0.5">{user.full_name}</dd>
              </div>
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wider text-neutral-400">
                  Work Email
                </dt>
                <dd className="text-neutral-700 mt-0.5">{user.email}</dd>
              </div>
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wider text-neutral-400">
                  Department &amp; Role
                </dt>
                <dd className="text-neutral-700 mt-0.5">
                  {user.department_name} &bull; {ROLE_LABELS[user.role]}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wider text-neutral-400">
                  Direct Manager
                </dt>
                <dd className="text-neutral-700 mt-0.5">
                  {user.manager_name ?? (user.role === "leadership" ? "Executive Level" : "Department Head")}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wider text-neutral-400">
                  Employment Contract
                </dt>
                <dd className="font-semibold text-[#171717] mt-0.5 tabular-nums">
                  {empMeta.label} &mdash; {user.weekly_capacity_hours}h / week
                </dd>
              </div>
              <div>
                <dt className="text-xs font-semibold uppercase tracking-wider text-neutral-400">
                  Paid Leave Eligibility (Sprint 2)
                </dt>
                <dd className="text-neutral-700 mt-0.5">
                  {user.paid_leave_eligible ? "Eligible per HR policy" : "Unpaid / Contractor terms"}
                </dd>
              </div>
            </dl>
          </div>

          {/* Privacy & Suggestion Consent Controls */}
          {privacy && (
            <div className="bg-white rounded-2xl border border-neutral-200/90 p-6">
              <div className="flex items-center gap-2 mb-1">
                <SlidersHorizontal className="w-4 h-4 text-[#E91D27]" />
                <h2 className="font-display text-base font-bold text-[#171717]">
                  Timesheet Suggestions &amp; Privacy Controls
                </h2>
              </div>
              <p className="text-xs text-neutral-500 mb-5">
                Suggested entries are never auto-submitted. Switch any work tool off at any time to fall back to manual entry.
              </p>

              <div className="divide-y divide-neutral-100">
                {(
                  [
                    [
                      "timesheet_suggestions_enabled",
                      "Enable Pre-filled Timesheet Suggestions",
                      "Master switch for Part 2 Worktool activity suggestions.",
                    ],
                    [
                      "calendar_enabled",
                      "Google Calendar Activity",
                      "Read events only from your calendar named 'Surge'.",
                    ],
                    [
                      "github_enabled",
                      "GitHub Commits & PR Activity",
                      "Allow commit/PR timestamps to group into suggested task durations.",
                    ],
                    [
                      "jira_enabled",
                      "Jira Issue & Worklog Activity",
                      "Allow transitioned Jira tasks to suggest project hours.",
                    ],
                    [
                      "share_activity_titles_with_manager",
                      "Share Activity Titles with Manager",
                      "When off, managers only see project totals and hours — raw meeting/commit titles remain private.",
                    ],
                  ] as const
                ).map(([field, title, desc]) => (
                  <div key={field} className="py-3.5 flex items-center justify-between gap-4">
                    <div>
                      <div className="text-sm font-semibold text-[#171717] flex items-center gap-1.5">
                        {field === "share_activity_titles_with_manager" && (
                          <EyeOff className="w-3.5 h-3.5 text-neutral-400" />
                        )}
                        {title}
                      </div>
                      <p className="text-xs text-neutral-500 mt-0.5">{desc}</p>
                    </div>
                    <button
                      type="button"
                      disabled={savingPrivacy}
                      onClick={() => void handleTogglePrivacy(field, !privacy[field])}
                      className={`relative inline-flex h-6 w-11 shrink-0 rounded-full transition-colors cursor-pointer ${
                        privacy[field] ? "bg-[#E91D27]" : "bg-neutral-200"
                      }`}
                    >
                      <span
                        className={`inline-block h-5 w-5 transform rounded-full bg-white shadow transition mt-0.5 ${
                          privacy[field] ? "translate-x-5.5" : "translate-x-0.5"
                        }`}
                      />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Right Column: Google SSO Status + Active Sessions */}
        <div className="lg:col-span-5 space-y-6">
          {/* Google SSO Authentication Card */}
          <div className="bg-white rounded-2xl border border-neutral-200/90 p-6">
            <div className="flex items-center justify-between gap-2 mb-2">
              <div className="flex items-center gap-2">
                <ShieldCheck className="w-4 h-4 text-[#E91D27]" />
                <h2 className="font-display text-base font-bold text-[#171717]">
                  Google Single Sign-On
                </h2>
              </div>
              <span
                className={`text-[11px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full ${
                  user.google_linked
                    ? "bg-emerald-50 text-emerald-700"
                    : "bg-amber-50 text-amber-700"
                }`}
              >
                {user.google_linked ? "Verified & Linked" : "Pending Link"}
              </span>
            </div>
            <p className="text-xs text-neutral-500 leading-relaxed mb-4">
              Your account authenticates via Google SSO.
            </p>
            <div className="rounded-xl bg-[#F7F7F8] border border-neutral-200/80 p-3.5 space-y-1.5 text-xs">
              <div className="flex items-center justify-between gap-2">
                <span className="text-neutral-500">Provider</span>
                <span className="font-semibold text-[#171717]">Google OAuth 2.0 / OIDC</span>
              </div>
              <div className="flex items-center justify-between gap-2">
                <span className="text-neutral-500">Linked Email</span>
                <span className="font-semibold text-[#171717] truncate">{user.email}</span>
              </div>
            </div>
          </div>

          {/* Work Calendars ('Surge' group only) */}
          <div className="bg-white rounded-2xl border border-neutral-200/90 p-6">
            <div className="flex items-center gap-2 mb-1">
              <Calendar className="w-4 h-4 text-[#E91D27]" />
              <h2 className="font-display text-base font-bold text-[#171717]">
                Google Calendar (Surge)
              </h2>
            </div>
            <p className="text-xs text-neutral-500 leading-relaxed mb-4">
              Only events inside your Google Calendar named <strong>Surge</strong> are read for timesheet suggestions.
            </p>
            <div className="space-y-3">
              {calendars.map((cal) => {
                const isConnected = cal.status === "connected";
                const isBusy = calendarBusy === cal.provider;
                return (
                  <div
                    key={cal.provider}
                    className="rounded-xl border border-neutral-200/80 bg-[#FAFAFB] p-3.5 space-y-2.5"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div>
                        <div className="text-sm font-semibold text-[#171717]">
                          Google Calendar
                        </div>
                        {cal.account_email && (
                          <div className="text-[11px] text-neutral-500">{cal.account_email}</div>
                        )}
                      </div>
                      <span
                        className={`text-[10px] font-bold uppercase tracking-wider px-2.5 py-0.5 rounded-full ${
                          isConnected && cal.surge_calendar_found
                            ? "bg-emerald-50 text-emerald-700"
                            : isConnected
                            ? "bg-amber-50 text-amber-800"
                            : "bg-neutral-200/80 text-neutral-600"
                        }`}
                      >
                        {isConnected && cal.surge_calendar_found
                          ? "Surge Linked"
                          : isConnected
                          ? "No 'Surge' Group"
                          : "Not Connected"}
                      </span>
                    </div>

                    {cal.surge_calendar_name && (
                      <div className="text-xs text-emerald-700 font-medium">
                        Matched: {cal.surge_calendar_name}
                      </div>
                    )}
                    {cal.last_sync_message && (
                      <div className="text-[11px] text-neutral-500">{cal.last_sync_message}</div>
                    )}

                    <div className="flex flex-wrap items-center gap-2 pt-0.5">
                      {!isConnected ? (
                        <button
                          type="button"
                          disabled={isBusy || !cal.oauth_configured}
                          onClick={() => void handleConnectCalendar(cal.provider)}
                          className="inline-flex items-center gap-1.5 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-3.5 py-1.5 transition cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                        >
                          <Link2 className="w-3.5 h-3.5" />
                          {isBusy
                            ? "Connecting..."
                            : cal.oauth_configured
                            ? "Connect"
                            : "Awaiting IT Setup"}
                        </button>
                      ) : (
                        <>
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleVerifyCalendar(cal.provider)}
                            className="inline-flex items-center gap-1.5 rounded-full border border-neutral-200 bg-white hover:border-[#171717] text-neutral-700 text-xs font-semibold px-3 py-1.5 transition cursor-pointer disabled:opacity-50"
                          >
                            <RefreshCw className={`w-3.5 h-3.5 ${isBusy ? "animate-spin" : ""}`} />
                            Re-check Surge Group
                          </button>
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleDisconnectCalendar(cal.provider)}
                            className="inline-flex items-center gap-1 text-xs font-semibold text-red-600 hover:text-red-800 px-2 py-1 cursor-pointer"
                          >
                            <Unlink className="w-3.5 h-3.5" />
                            Disconnect
                          </button>
                        </>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          {/* Active Sessions */}
          <div className="bg-white rounded-2xl border border-neutral-200/90 p-6">
            <div className="flex items-center justify-between gap-3 mb-4">
              <div className="flex items-center gap-2">
                <Laptop className="w-4 h-4 text-[#E91D27]" />
                <h2 className="font-display text-base font-bold text-[#171717]">
                  Active Sessions ({sessions.length})
                </h2>
              </div>
              <button
                type="button"
                onClick={() => void logoutAll()}
                className="inline-flex items-center gap-1 text-xs font-semibold text-red-600 hover:text-red-800 cursor-pointer"
              >
                <LogOut className="w-3.5 h-3.5" />
                Sign out all
              </button>
            </div>

            <div className="space-y-2.5">
              {sessions.length === 0 ? (
                <p className="text-xs text-neutral-400">No active refresh sessions recorded.</p>
              ) : (
                sessions.map((s) => (
                  <div
                    key={s.id}
                    className="rounded-xl border border-neutral-200/80 p-3 flex items-center justify-between gap-3"
                  >
                    <div className="min-w-0">
                      <div className="text-xs font-semibold text-[#171717] truncate">
                        {s.user_agent}
                      </div>
                      <div className="text-[11px] text-neutral-500 mt-0.5 tabular-nums">
                        IP: {s.ip_address} &bull; Expires{" "}
                        {new Date(s.expires_at).toLocaleDateString()}
                        {s.is_current && (
                          <span className="ml-2 text-emerald-700 font-semibold">Current</span>
                        )}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => void handleRevokeSession(s.id)}
                      className="p-1.5 rounded-lg text-neutral-400 hover:text-red-600 hover:bg-red-50 transition cursor-pointer"
                      title="Revoke session"
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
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
