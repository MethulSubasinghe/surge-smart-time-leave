import React, { useCallback, useEffect, useState } from "react";
import {
  CheckCircle2,
  KeyRound,
  Laptop,
  Link2,
  LogOut,
  ShieldAlert,
  SlidersHorizontal,
  Trash2,
} from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import {
  evaluatePasswordPolicy,
  PasswordPolicyChecklist,
} from "../../shared/components/PasswordPolicyChecklist";
import {
  EMPLOYMENT_DEFAULTS,
  ROLE_LABELS,
  type PrivacySettings,
  type SessionInfo,
  type SourceInfo,
} from "../../shared/types";
import { GoogleCalendar } from "./GoogleCalendar";
import { SourceHealth } from "./SourceHealth";
import { useAuth } from "../auth/AuthContext";

const TOOL_NAMES: Record<string, string> = { github: "GitHub", jira: "Jira", google: "Google Calendar" };
// google_leave: the same connection, with permission to write approved leave.
type ConnectTarget = SourceInfo["source"] | "google" | "google_leave";
const CONNECTING_KEY = "surge_connecting"; // the error redirect names no tool, so remember which one we started
const LEAVE_WAS_ON_KEY = "surge_connecting_leave"; // the consent that comes back can lack writing
const GOOGLE_CONNECTED = "Google Calendar connected. Press Sync now to read your meetings, or open My timesheet.";

const LEAVE_NOT_ALLOWED =
  "Your leave is not shown in Google Calendar, because access to events was not allowed. Nothing was changed, and reading your meetings goes on as before.";
// Switching leave on: the connection there was is still there.
const LEAVE_ERRORS: Record<string, string> = {
  scope: LEAVE_NOT_ALLOWED,
  denied: "Your leave is not shown in Google Calendar, because the sign-in was cancelled. Nothing was changed.",
  exchange: "Google did not confirm the permission, so your leave is not shown in Google Calendar. Nothing was changed. Please try again later.",
  collection_off: "Your leave is not shown in Google Calendar, because Calendar Meetings is switched off. Turn it on first.",
};

const CONNECT_ERRORS: Record<string, (tool: string) => string> = {
  state: () => "The connection took too long or was started in another browser. Please try again.",
  denied: (tool) => `${tool} was not connected because the sign-in was cancelled.`,
  exchange: (tool) => `We could not confirm your ${tool} account. Please try again later.`,
  inactive: (tool) => `That ${tool} account is not active. Use your active work account.`,
  taken: (tool) => `That ${tool} account is already linked to someone else. Ask IT.`,
  mismatch: (tool) => `You already have a different ${tool} account linked. Ask IT to change it.`,
  scope: (tool) => `${tool} was not connected, because reading your calendar was not allowed. Connect again and keep that permission ticked.`,
  collection_off: (tool) => `${tool} was not connected, because Calendar Meetings is switched off. Turn it on first.`,
  leave_scope: () => LEAVE_NOT_ALLOWED,
  user_inactive: () => "Your Surge account is not active, so nothing was connected.",
};

// The backend sends the browser back to /?connected=<tool> or /?connect_error=<code> after "Connect".
// Captured at load and shown once: a later re-render or remount must not lose or repeat it.
const LOAD_SEARCH = window.location.search;
let connectResultShown = false;

function readConnectResult(): { message: string | null; error: string | null; leaveAsked?: boolean } {
  if (connectResultShown) return { message: null, error: null };
  const search = new URLSearchParams(LOAD_SEARCH);
  const connected = search.get("connected");
  const failed = search.get("connect_error");
  if (connected && Object.hasOwn(TOOL_NAMES, connected)) {
    if (connected === "google")
      return { message: GOOGLE_CONNECTED, error: null, leaveAsked: sessionStorage.getItem(LEAVE_WAS_ON_KEY) !== null };
    return { message: `${TOOL_NAMES[connected]} account connected.`, error: null };
  }
  if (failed) {
    const pending = sessionStorage.getItem(CONNECTING_KEY) ?? "";
    if (pending === "google_leave" && Object.hasOwn(LEAVE_ERRORS, failed)) return { message: null, error: LEAVE_ERRORS[failed] };
    const tool = Object.hasOwn(TOOL_NAMES, pending) ? TOOL_NAMES[pending] : "tool";
    return { message: null, error: (Object.hasOwn(CONNECT_ERRORS, failed) ? CONNECT_ERRORS[failed] : CONNECT_ERRORS.exchange)(tool) };
  }
  return { message: null, error: null };
}

export const AccountSecurityPage: React.FC = () => {
  const { user, refreshUser, logout, logoutAll } = useAuth();
  const [sessions, setSessions] = useState<SessionInfo[]>([]);
  const [privacy, setPrivacy] = useState<PrivacySettings | null>(user?.privacy ?? null);
  const [savingPrivacy, setSavingPrivacy] = useState(false);
  const [sources, setSources] = useState<SourceInfo[]>([]);
  const [sourcesError, setSourcesError] = useState<string | null>(null);
  const [connecting, setConnecting] = useState<ConnectTarget | null>(null);
  const [connectError, setConnectError] = useState<{ provider: ConnectTarget; text: string } | null>(null);

  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [pwSaving, setPwSaving] = useState(false);

  const [connectResult] = useState(readConnectResult);
  const [message, setMessage] = useState<string | null>(connectResult.message);
  const [error, setError] = useState<string | null>(connectResult.error);

  useEffect(() => {
    // Show the connect result once: drop it from the address bar so a reload does not repeat it.
    connectResultShown = true;
    const url = new URL(window.location.href);
    if (!url.searchParams.has("connected") && !url.searchParams.has("connect_error")) return;
    url.searchParams.delete("connected");
    url.searchParams.delete("connect_error");
    window.history.replaceState(null, "", url);
    sessionStorage.removeItem(CONNECTING_KEY);
    sessionStorage.removeItem(LEAVE_WAS_ON_KEY);
  }, []);

  const loadSessions = useCallback(async () => {
    try {
      const list = await apiRequest<SessionInfo[]>("/api/auth/me/sessions");
      setSessions(list);
    } catch {
      setSessions([]);
    }
  }, []);

  const loadSources = useCallback(async () => {
    try {
      setSources(await apiRequest<SourceInfo[]>("/api/integrations/sources/me"));
      setSourcesError(null);
    } catch (err) {
      setSources([]);
      setSourcesError(err instanceof ApiError ? err.detail : "Unable to load where your suggestions come from.");
    }
  }, []);

  useEffect(() => {
    void loadSources();
  }, [loadSources]);

  useEffect(() => {
    void loadSessions();
    if (user?.privacy) {
      setPrivacy(user.privacy);
    }
  }, [loadSessions, user?.privacy]);

  useEffect(() => {
    // Back from the sign-in page with the browser's Back button: the page can be restored as it was left.
    const onShow = (e: PageTransitionEvent) => e.persisted && setConnecting(null);
    window.addEventListener("pageshow", onShow);
    return () => window.removeEventListener("pageshow", onShow);
  }, []);

  if (!user) return null;

  const calendarLeave = sources.find((s) => s.source === "calendar")?.live_calendar?.leave;
  // What Google allowed is only known from the sources, which load later.
  const shownMessage =
    message !== GOOGLE_CONNECTED || !connectResult.leaveAsked || !calendarLeave
      ? message
      : calendarLeave.enabled
      ? "Your approved leave will be shown in Google Calendar. Press Sync now to write it and to read your meetings, or open My timesheet."
      : `${GOOGLE_CONNECTED} New leave is not written there, because access to events was not allowed.`;

  const handleTogglePrivacy = async (key: keyof PrivacySettings, value: boolean) => {
    if (!privacy) return;
    setError(null);
    setMessage(null);
    setConnectError(null);
    setSavingPrivacy(true);
    try {
      const updated = await apiRequest<PrivacySettings>("/api/auth/me/privacy", {
        method: "PUT",
        body: JSON.stringify({ [key]: value }),
      });
      setPrivacy(updated);
      await Promise.all([refreshUser(), loadSources()]);
      setMessage("Privacy preferences saved.");
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to update privacy setting.");
    } finally {
      setSavingPrivacy(false);
    }
  };

  const handleConnect = async (provider: ConnectTarget) => {
    if (connecting) return;
    setConnectError(null);
    setError(null);
    setMessage(null);
    setConnecting(provider);
    try {
      const { authorize_url } = await apiRequest<{ authorize_url: string }>(
        `/api/integrations/${provider === "google_leave" ? "google/connect?leave_events=true" : `${provider}/connect`}`,
        { method: "POST" }
      );
      sessionStorage.setItem(CONNECTING_KEY, provider);
      if (provider === "google_leave" || (provider === "google" && calendarLeave?.enabled)) sessionStorage.setItem(LEAVE_WAS_ON_KEY, "1");
      else sessionStorage.removeItem(LEAVE_WAS_ON_KEY);
      // A full page navigation: the provider's sign-in page cannot run inside the app.
      window.location.assign(authorize_url);
    } catch (err) {
      const text = err instanceof ApiError ? err.detail : `Could not start connecting ${TOOL_NAMES[provider] ?? TOOL_NAMES.google}.`;
      setConnectError({ provider, text });
      setConnecting(null); // on success the page is leaving, so the button stays disabled
    }
  };

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setMessage(null);
    if (newPassword !== confirmPassword) {
      setError("New password and confirmation do not match.");
      return;
    }
    setPwSaving(true);
    try {
      await apiRequest<{ message: string }>("/api/auth/me/password", {
        method: "PUT",
        body: JSON.stringify({
          current_password: currentPassword,
          new_password: newPassword,
        }),
      });
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      await logout();
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Failed to change password.");
    } finally {
      setPwSaving(false);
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
            Control what work tools may suggest timesheet entries, rotate your password, and manage signed-in devices.
          </p>
        </div>
      </div>

      {error && (
        <div role="alert" className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 flex items-center gap-2">
          <ShieldAlert className="w-4 h-4 shrink-0" />
          {error}
        </div>
      )}
      {shownMessage && (
        <div role="status" className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-800 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          {shownMessage}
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
                      "Master switch for suggested timesheet lines from your work tools and in-app work.",
                    ],
                    [
                      "calendar_enabled",
                      "Calendar Meetings",
                      "Allow meetings from your calendar file or your connected Google Calendar to suggest time blocks.",
                    ],
                    [
                      "github_enabled",
                      "GitHub Commits & PR Activity",
                      "Allow commit/PR timestamps to group into suggested task durations.",
                    ],
                    [
                      "jira_enabled",
                      "Jira Issue Activity",
                      "Allow transitioned Jira tasks to suggest project hours.",
                    ],
                  ] as const
                ).map(([field, title, desc]) => (
                  <div key={field} className="py-3.5 flex items-center justify-between gap-4">
                    <div>
                      <div className="text-sm font-semibold text-[#171717] flex items-center gap-1.5">
                        {title}
                      </div>
                      <p className="text-xs text-neutral-500 mt-0.5">{desc}</p>
                    </div>
                    <button
                      type="button"
                      role="switch"
                      aria-checked={privacy[field]}
                      aria-label={title}
                      // aria-disabled, not disabled: disabling the focused switch drops keyboard focus to the page (NFR-19).
                      aria-disabled={savingPrivacy}
                      onClick={() => !savingPrivacy && void handleTogglePrivacy(field, !privacy[field])}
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

          {/* Tool accounts: the person connects their own GitHub / Jira account once (OAuth) */}
          {sources.some((src) => src.source !== "calendar") && (
            <section aria-labelledby="tool-accounts-title" className="bg-white rounded-2xl border border-neutral-200/90 p-6">
              <div className="flex items-center gap-2 mb-1">
                <Link2 className="w-4 h-4 text-[#E91D27]" />
                <h2 id="tool-accounts-title" className="font-display text-base font-bold text-[#171717]">
                  Tool accounts
                </h2>
              </div>
              <p className="text-xs text-neutral-500 mb-4">
                Connect your own work accounts so your GitHub and Jira activity is recognised as yours.
              </p>
              <ul className="divide-y divide-neutral-100">
                {sources
                  .filter((src) => src.source !== "calendar")
                  .map((src) => {
                    const tool = TOOL_NAMES[src.source];
                    return (
                      <li key={src.source} className="py-3 flex flex-wrap items-center justify-between gap-3">
                        <div className="min-w-0">
                          <div className="text-sm font-semibold text-[#171717]">{tool}</div>
                          {src.connected && src.handle && (
                            <div className="text-xs font-mono text-neutral-600 truncate">{src.handle}</div>
                          )}
                        </div>
                        {src.connected ? (
                          <span className="inline-flex items-center gap-1 text-xs font-semibold text-emerald-700">
                            <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                            Connected
                          </span>
                        ) : src.connect_available ? (
                          <button
                            type="button"
                            // aria-disabled, not disabled: keeps keyboard focus on the button if the request fails (NFR-19).
                            aria-disabled={connecting !== null}
                            onClick={() => void handleConnect(src.source)}
                            className="rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-4 py-2 transition-colors cursor-pointer aria-disabled:opacity-50 aria-disabled:cursor-not-allowed focus:outline-none focus-visible:ring-2 focus-visible:ring-[#E91D27] focus-visible:ring-offset-2"
                          >
                            {connecting === src.source ? `Connecting ${tool}...` : `Connect ${tool}`}
                          </button>
                        ) : (
                          <span className="text-xs text-neutral-500">Not set up yet; IT can link it for you.</span>
                        )}
                        {connectError?.provider === src.source && (
                          <p role="alert" className="basis-full text-xs text-[#E91D27]">{connectError.text}</p>
                        )}
                      </li>
                    );
                  })}
              </ul>
            </section>
          )}

          {/* Where suggestions come from (US15-01): read-only, per source */}
          {(sources.length > 0 || sourcesError) && (
            <section aria-labelledby="sources-title" className="bg-white rounded-2xl border border-neutral-200/90 p-6">
              <h2 id="sources-title" className="font-display text-base font-bold text-[#171717] mb-1">
                Where your suggestions come from
              </h2>
              <p className="text-xs text-neutral-500 mb-4">
                What each work tool sends, why, and when it last sent something. Only you see the details.
              </p>
              {sourcesError && (
                <p role="alert" className="text-xs text-[#E91D27]">{sourcesError}</p>
              )}
              <dl className="divide-y divide-neutral-100">
                {sources.map((src) => (
                  <div key={src.source} className="py-3 text-xs space-y-1">
                    <dt className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold text-[#171717]">
                        {{ github: "GitHub", jira: "Jira", calendar: "Calendar" }[src.source]}
                      </span>
                      <span
                        className={`text-[10px] px-1.5 py-0.5 rounded ${
                          src.enabled ? "bg-emerald-50 text-emerald-700" : "bg-neutral-100 text-neutral-600"
                        }`}
                      >
                        {src.enabled ? "on" : "off"}
                      </span>
                      <span className="text-[10px] px-1.5 py-0.5 rounded bg-neutral-100 text-neutral-600">
                        {src.has_demo_data ? "demo data" : "live"}
                      </span>
                    </dt>
                    <dd className="text-neutral-600">{src.purpose}</dd>
                    <dd className="text-neutral-600">
                      <span className="font-semibold">Fields collected:</span> {src.fields_collected.join(", ")}
                    </dd>
                    <SourceHealth src={src} />
                    {src.live_calendar && (
                      <dd>
                        <GoogleCalendar
                          live={src.live_calendar}
                          enabled={src.enabled}
                          connecting={connecting === "google" || connecting === "google_leave" ? connecting : null}
                          connectBlocked={connecting !== null}
                          connectError={connectError}
                          onConnect={(target) => void handleConnect(target)}
                          onChanged={() => {
                            setMessage(null); // "connected" would contradict what happened since
                            setError(null);
                            setConnectError(null);
                            return loadSources();
                          }}
                        />
                      </dd>
                    )}
                  </div>
                ))}
              </dl>
            </section>
          )}
        </div>

        {/* Right Column: Password Change + Active Sessions */}
        <div className="lg:col-span-5 space-y-6">
          {/* Change Password */}
          <div className="bg-white rounded-2xl border border-neutral-200/90 p-6">
            <div className="flex items-center gap-2 mb-1">
              <KeyRound className="w-4 h-4 text-[#E91D27]" />
              <h2 className="font-display text-base font-bold text-[#171717]">
                Change Password
              </h2>
            </div>
            <p className="text-xs text-neutral-500 mb-4">
              Must be at least 12 characters with uppercase, lowercase, a number, and a symbol.
              Changing your password revokes all active sessions.
            </p>

            <form onSubmit={handleChangePassword} className="space-y-3">
              <input
                type="password"
                required
                placeholder="Current password"
                value={currentPassword}
                onChange={(e) => setCurrentPassword(e.target.value)}
                className="w-full px-3.5 py-2.5 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm focus:outline-none focus:border-[#171717]"
              />
              <input
                type="password"
                required
                placeholder="New password (e.g. SurgeNew#2026!)"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                className="w-full px-3.5 py-2.5 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm focus:outline-none focus:border-[#171717]"
              />
              <PasswordPolicyChecklist password={newPassword} />
              <input
                type="password"
                required
                placeholder="Confirm new password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                className="w-full px-3.5 py-2.5 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm focus:outline-none focus:border-[#171717]"
              />
              <button
                type="submit"
                disabled={pwSaving || !evaluatePasswordPolicy(newPassword).isValid}
                className="w-full rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-sm font-semibold py-2.5 transition-colors disabled:opacity-50 cursor-pointer"
              >
                {pwSaving ? "Updating password..." : "Update Password & Sign Out"}
              </button>
            </form>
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
