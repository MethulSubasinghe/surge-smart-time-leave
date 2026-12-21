import React, { useEffect, useState } from "react";
import { ArrowRight, Lock, Mail, ShieldCheck, Sparkles, Users } from "lucide-react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { SurgeLogo } from "../../shared/components/SurgeLogo";
import type { DemoAccount } from "../../shared/types";
import { useAuth } from "./AuthContext";

export const LoginPage: React.FC = () => {
  const { login, demoLogin } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [demoLoadingEmail, setDemoLoadingEmail] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [demoAccounts, setDemoAccounts] = useState<DemoAccount[]>([]);

  useEffect(() => {
    apiRequest<DemoAccount[]>("/api/auth/demo-accounts", {}, { skipAuthRetry: true })
      .then(setDemoAccounts)
      .catch(() => setDemoAccounts([]));
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      await login(email.trim(), password);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Unable to sign in. Please try again.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleDemoLogin = async (demoEmail: string) => {
    setError(null);
    setDemoLoadingEmail(demoEmail);
    try {
      await demoLogin(demoEmail);
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : "Demo login failed.");
    } finally {
      setDemoLoadingEmail(null);
    }
  };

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
            Built across Surge&apos;s four client sectors — Design, Marketing, Technology, and
            Robotics — alongside HR, IT, and Leadership with hardened role isolation.
          </p>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
            <div className="rounded-xl bg-white/[0.07] border border-white/10 p-3.5 backdrop-blur-sm">
              <div className="flex items-center gap-2 font-semibold text-white mb-1">
                <ShieldCheck className="w-4 h-4 text-[#E91D27]" />
                Hardened Auth &amp; Audit
              </div>
              <p className="text-white/65 leading-relaxed">
                bcrypt hashing, rotating JWT sessions with replay detection &amp; brute-force lockouts.
              </p>
            </div>
            <div className="rounded-xl bg-white/[0.07] border border-white/10 p-3.5 backdrop-blur-sm">
              <div className="flex items-center gap-2 font-semibold text-white mb-1">
                <Users className="w-4 h-4 text-[#E91D27]" />
                Surge Org &amp; Roles
              </div>
              <p className="text-white/65 leading-relaxed">
                7-unit hierarchy, HR &rarr; IT onboarding/termination &amp; standalone sector PM roles.
              </p>
            </div>
          </div>
        </div>

        <div className="relative z-10 flex items-center justify-between text-xs text-white/50 pt-6 border-t border-white/10">
          <span>Surge Global &bull; Modular Monolith</span>
          <span>Sprint 1 &mdash; Time, Access &amp; Approvals</span>
        </div>
      </div>

      {/* Right Login & Demo Persona Workspace */}
      <div className="lg:col-span-7 flex items-center justify-center p-6 sm:p-10 lg:p-14">
        <div className="w-full max-w-2xl space-y-8">
          {/* Standard JWT Login Card */}
          <div className="bg-white rounded-2xl border border-neutral-200/90 shadow-xs p-7 sm:p-9">
            <div className="mb-6">
              <h2 className="font-display text-2xl font-bold text-[#171717]">
                Sign in to Surge
              </h2>
              <p className="text-sm text-neutral-500 mt-1">
                Use your Surge Global work email and password to access your portal.
              </p>
            </div>

            {error && (
              <div className="mb-5 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
                {error}
              </div>
            )}

            <form onSubmit={handleSubmit} className="space-y-4">
              <div>
                <label className="block text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-1.5">
                  Work Email
                </label>
                <div className="relative">
                  <Mail className="w-4 h-4 text-neutral-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
                  <input
                    type="email"
                    required
                    autoComplete="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="name@surge.global"
                    className="w-full pl-10 pr-4 py-2.5 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm text-[#171717] focus:outline-none focus:bg-white focus:border-[#171717] transition"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold uppercase tracking-wider text-neutral-500 mb-1.5">
                  Password
                </label>
                <div className="relative">
                  <Lock className="w-4 h-4 text-neutral-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
                  <input
                    type="password"
                    required
                    autoComplete="current-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="••••••••"
                    className="w-full pl-10 pr-4 py-2.5 rounded-xl border border-neutral-200 bg-[#FAFAFB] text-sm text-[#171717] focus:outline-none focus:bg-white focus:border-[#171717] transition"
                  />
                </div>
              </div>

              <div className="pt-1 flex items-center justify-between gap-4">
                {/* Only where demo login is on: production seeds a different password. */}
                <span className="text-xs text-neutral-400">
                  {demoAccounts.length > 0 && (
                    <>Demo password for manual testing: <code className="text-neutral-600 font-medium">SurgeGlobal2026!</code></>
                  )}
                </span>
                <button
                  type="submit"
                  disabled={submitting}
                  className="inline-flex items-center gap-2 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-sm font-semibold px-6 py-2.5 transition-colors disabled:opacity-50 cursor-pointer"
                >
                  {submitting ? "Signing in..." : "Sign in"}
                  <ArrowRight className="w-4 h-4" />
                </button>
              </div>
            </form>
          </div>

          {/* Environment-Gated One-Click Demo Personas */}
          {demoAccounts.length > 0 && (
            <div className="bg-white rounded-2xl border border-neutral-200/90 shadow-xs p-6 sm:p-7">
              <div className="flex items-center justify-between gap-3 mb-4">
                <div className="flex items-center gap-2">
                  <Sparkles className="w-4 h-4 text-[#E91D27]" />
                  <h3 className="font-display text-sm font-bold text-[#171717]">
                    One-Click Demo Role Access
                  </h3>
                </div>
                <span className="text-[11px] font-medium px-2.5 py-0.5 rounded-full bg-neutral-100 text-neutral-600">
                  Dev / Demo Mode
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
                      onClick={() => handleDemoLogin(acc.email)}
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
