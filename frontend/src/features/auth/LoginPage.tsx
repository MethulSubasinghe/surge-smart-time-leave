import React, { useEffect, useState } from "react";
import { AlertTriangle, ShieldCheck, Sparkles, Users } from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { SurgeLogo } from "../../shared/components/SurgeLogo";
import type { DemoAccount, GoogleAuthConfig } from "../../shared/types";
import { useAuth } from "./AuthContext";

const GoogleIcon: React.FC<{ className?: string }> = ({ className = "w-5 h-5" }) => (
  <svg className={className} viewBox="0 0 24 24" aria-hidden="true">
    <path
      fill="#4285F4"
      d="M23.745 12.27c0-.79-.07-1.54-.19-2.27h-11.3v4.51h6.47c-.29 1.48-1.14 2.73-2.4 3.58v3h3.86c2.26-2.09 3.56-5.17 3.56-8.82z"
    />
    <path
      fill="#34A853"
      d="M12.255 24c3.24 0 5.95-1.08 7.93-2.91l-3.86-3c-1.08.72-2.45 1.16-4.07 1.16-3.13 0-5.78-2.11-6.73-4.96h-3.98v3.09C3.515 21.3 7.565 24 12.255 24z"
    />
    <path
      fill="#FBBC05"
      d="M5.525 14.29c-.25-.72-.38-1.49-.38-2.29s.14-1.57.38-2.29V6.62h-3.98a11.86 11.86 0 000 10.76l3.98-3.09z"
    />
    <path
      fill="#EA4335"
      d="M12.255 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C18.205 1.19 15.495 0 12.255 0c-4.69 0-8.74 2.7-10.71 6.62l3.98 3.09c.95-2.85 3.6-4.96 6.73-4.96z"
    />
  </svg>
);

export const LoginPage: React.FC = () => {
  const { authError, clearAuthError, demoLogin } = useAuth();
  const [config, setConfig] = useState<GoogleAuthConfig | null>(null);
  const [demoAccounts, setDemoAccounts] = useState<DemoAccount[]>([]);
  const [redirecting, setRedirecting] = useState(false);
  const [demoLoadingEmail, setDemoLoadingEmail] = useState<string | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    apiRequest<GoogleAuthConfig>("/api/auth/google/config", {}, { skipAuthRetry: true })
      .then(setConfig)
      .catch(() => setConfig(null));
    apiRequest<DemoAccount[]>("/api/auth/demo-accounts", {}, { skipAuthRetry: true })
      .then(setDemoAccounts)
      .catch(() => setDemoAccounts([]));
  }, []);

  const handleGoogleSignIn = () => {
    clearAuthError();
    setLocalError(null);
    setRedirecting(true);
    window.location.href = "/api/auth/google/login";
  };

  const handleDemoLogin = async (email: string) => {
    clearAuthError();
    setLocalError(null);
    setDemoLoadingEmail(email);
    try {
      await demoLogin(email);
    } catch (err) {
      setLocalError(err instanceof ApiError ? err.detail : "Demo login failed.");
    } finally {
      setDemoLoadingEmail(null);
    }
  };

  const displayError = localError || authError;

  return (
    <div className="min-h-screen grid grid-cols-1 lg:grid-cols-12 bg-[#F7F7F8]">
      {/* Left Brand Panel — Surge Editorial Crimson & Charcoal */}
      <div className="lg:col-span-5 surge-hero-gradient text-white p-8 sm:p-12 lg:p-14 flex flex-col justify-between relative overflow-hidden">
        <div className="relative z-10">
          <SurgeLogo variant="light" />
        </div>

        <div className="relative z-10 my-12 lg:my-0 max-w-md">
          <div className="flex items-start gap-4 mb-6">
            <span className="w-1 self-stretch rounded-full bg-[#E91D27] shrink-0" />
            <div>
              <p className="text-xs font-semibold uppercase tracking-[0.16em] text-white/70 mb-2">
                Surge Global Workforce Platform
              </p>
              <h1 className="font-display text-3xl sm:text-4xl font-extrabold leading-[1.12] tracking-tight">
                Smart time &amp; leave in one consistent picture.
              </h1>
            </div>
          </div>

          <p className="text-sm sm:text-[15px] text-white/75 leading-relaxed mb-8">
            Unified time tracking, projects, and leave management across Surge&apos;s sectors and
            internal teams.
          </p>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
            <div className="rounded-xl bg-white/[0.07] border border-white/10 p-3.5 backdrop-blur-sm">
              <div className="flex items-center gap-2 font-semibold text-white mb-1">
                <ShieldCheck className="w-4 h-4 text-[#E91D27]" />
                Google SSO
              </div>
              <p className="text-white/65 leading-relaxed">
                Protected by organization single sign-on and session auditing.
              </p>
            </div>
            <div className="rounded-xl bg-white/[0.07] border border-white/10 p-3.5 backdrop-blur-sm">
              <div className="flex items-center gap-2 font-semibold text-white mb-1">
                <Users className="w-4 h-4 text-[#E91D27]" />
                Role-Scoped Access
              </div>
              <p className="text-white/65 leading-relaxed">
                Tailored workspaces for Sectors, HR, IT, and Leadership.
              </p>
            </div>
          </div>
        </div>

        <div className="relative z-10 flex items-center justify-between text-xs text-white/50 pt-6 border-t border-white/10">
          <span>Surge Global</span>
          <span>Smart Time &amp; Leave</span>
        </div>
      </div>

      {/* Right Google SSO + Dev Demo Workspace */}
      <div className="lg:col-span-7 flex items-center justify-center p-6 sm:p-10 lg:p-14">
        <div className="w-full max-w-2xl space-y-6">
          <div className="bg-white rounded-2xl border border-neutral-200/90 shadow-xs p-7 sm:p-9">
            <div className="mb-6">
              <h2 className="font-display text-2xl sm:text-3xl font-extrabold text-[#171717]">
                Sign in to Surge
              </h2>
              <p className="text-sm text-neutral-500 mt-1">
                Use your Surge Google account to continue.
              </p>
            </div>

            {displayError && (
              <div className="mb-5 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700 flex items-start gap-2.5">
                <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
                <div>{displayError}</div>
              </div>
            )}

            <button
              type="button"
              disabled={redirecting || (config !== null && !config.configured)}
              onClick={handleGoogleSignIn}
              className="w-full inline-flex items-center justify-center gap-3 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-sm font-semibold px-6 py-3.5 transition-colors disabled:opacity-50 cursor-pointer shadow-xs"
            >
              <span className="bg-white rounded-full p-1 flex items-center justify-center">
                <GoogleIcon className="w-4 h-4" />
              </span>
              {redirecting ? "Redirecting to Google..." : "Continue with Google"}
            </button>

            <p className="mt-4 text-center text-xs text-neutral-400">
              Need access? Contact HR or IT to provision your account.
            </p>

            {config && !config.configured && (
              <div className="mt-4 rounded-xl border border-amber-200 bg-amber-50 p-3.5 text-xs text-amber-900">
                Google SSO is not configured on this server yet. Contact IT.
              </div>
            )}
          </div>

          {/* Environment-Gated One-Click Demo Role Access */}
          {demoAccounts.length > 0 && (
            <div className="bg-white rounded-2xl border border-neutral-200/90 shadow-xs p-6 sm:p-7">
              <div className="flex items-center justify-between gap-3 mb-4">
                <div className="flex items-center gap-2">
                  <Sparkles className="w-4 h-4 text-[#E91D27]" />
                  <h3 className="font-display text-sm font-bold text-[#171717]">
                    Demo Role Access
                  </h3>
                </div>
                <span className="text-[11px] font-medium px-2.5 py-0.5 rounded-full bg-neutral-100 text-neutral-600">
                  Dev Mode
                </span>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                {demoAccounts.map((acc) => {
                  const isBusy = demoLoadingEmail === acc.email;
                  return (
                    <button
                      key={acc.email}
                      type="button"
                      disabled={demoLoadingEmail !== null}
                      onClick={() => void handleDemoLogin(acc.email)}
                      className="text-left p-3 rounded-xl border border-neutral-200 hover:border-[#E91D27] hover:bg-[#E91D27]/[0.03] transition group cursor-pointer disabled:opacity-60"
                    >
                      <div className="flex items-center justify-between gap-1.5 mb-1">
                        <span className="text-[10px] font-bold uppercase tracking-wider text-[#E91D27]">
                          {acc.badge}
                        </span>
                        <span className="text-[10px] font-medium text-neutral-400 tabular-nums">
                          {acc.weekly_capacity_hours}h
                        </span>
                      </div>
                      <div className="text-sm font-semibold text-[#171717] group-hover:text-[#E91D27] transition-colors truncate">
                        {isBusy ? "Signing in..." : acc.full_name}
                      </div>
                      <div className="text-[11px] text-neutral-500 mt-0.5 line-clamp-2 leading-snug">
                        {acc.summary}
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
