import React from "react";
import {
  Clock,
  FolderKanban,
  LayoutDashboard,
  Link2,
  LogOut,
  ShieldAlert,
  UserCog,
  Users,
} from "lucide-react";
import { useAuth } from "../../features/auth/AuthContext";
import { SurgeLogo } from "./SurgeLogo";

export type NavTab =
  | "overview"
  | "timesheets"
  | "users"
  | "projects"
  | "worktools"
  | "audit_logs"
  | "account";

interface LayoutProps {
  activeTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  children: React.ReactNode;
}

export const Layout: React.FC<LayoutProps> = ({ activeTab, onSelectTab, children }) => {
  const { user, logout } = useAuth();
  if (!user) return null;

  const caps = user.capabilities;
  const canSeeDirectory = caps.can_view_full_directory || user.role === "manager";

  const navItems: { id: NavTab; label: string; icon: React.ReactNode; visible: boolean }[] = [
    {
      id: "overview",
      label: "Overview",
      icon: <LayoutDashboard className="w-4 h-4" />,
      visible: true,
    },
    {
      id: "timesheets",
      label: "Timesheets",
      icon: <Clock className="w-4 h-4" />,
      visible: true,
    },
    {
      id: "users",
      label: caps.can_manage_users ? "User Portal" : "Department Roster",
      icon: <Users className="w-4 h-4" />,
      visible: canSeeDirectory,
    },
    {
      id: "projects",
      label: "Jira Projects",
      icon: <FolderKanban className="w-4 h-4" />,
      visible: caps.can_view_projects,
    },
    {
      id: "worktools",
      label: "Worktools & Access",
      icon: <Link2 className="w-4 h-4" />,
      visible: caps.can_manage_integrations,
    },
    {
      id: "audit_logs",
      label: "Security Audit",
      icon: <ShieldAlert className="w-4 h-4" />,
      visible: caps.can_view_audit_logs,
    },
    {
      id: "account",
      label: "Account & Security",
      icon: <UserCog className="w-4 h-4" />,
      visible: true,
    },
  ];

  const roleDisplay =
    user.role === "leadership"
      ? "Leadership"
      : user.role === "manager"
      ? `${user.department_name} Manager`
      : user.role === "project_manager"
      ? `${user.department_name} Project Manager`
      : `${user.department_name} Employee`;

  return (
    <div className="min-h-screen flex flex-col bg-[#F7F7F8]">
      {/* Surge Global Minimalist 3-Zone Top Header */}
      <header className="sticky top-0 z-30 h-16 bg-white/95 backdrop-blur border-b border-neutral-200/80">
        <div className="max-w-7xl mx-auto h-full px-4 sm:px-6 lg:px-8 flex items-center justify-between gap-4">
          {/* Left: Surge Logo */}
          <button
            type="button"
            onClick={() => onSelectTab("overview")}
            className="cursor-pointer focus:outline-none"
          >
            <SurgeLogo variant="dark" />
          </button>

          {/* Center: Clean Horizontal Navigation Links */}
          <nav className="hidden md:flex items-center gap-1 h-full">
            {navItems
              .filter((item) => item.visible)
              .map((item) => {
                const isActive = activeTab === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => onSelectTab(item.id)}
                    className={`relative h-full px-3.5 inline-flex items-center gap-2 text-sm font-medium transition-colors cursor-pointer ${
                      isActive
                        ? "text-[#171717]"
                        : "text-neutral-500 hover:text-[#171717]"
                    }`}
                  >
                    <span className={isActive ? "text-[#E91D27]" : "text-neutral-400"}>
                      {item.icon}
                    </span>
                    {item.label}
                    {isActive && (
                      <span className="absolute bottom-0 left-3 right-3 h-[2px] rounded-full bg-[#E91D27]" />
                    )}
                  </button>
                );
              })}
          </nav>

          {/* Right: User Identity + Pill Logout CTA */}
          <div className="flex items-center gap-3">
            {user.avatar_url && (
              <img
                src={user.avatar_url}
                alt={user.full_name}
                referrerPolicy="no-referrer"
                className="w-8 h-8 rounded-full border border-neutral-200 object-cover hidden sm:block"
              />
            )}
            <div className="hidden sm:block text-right leading-tight">
              <div className="text-sm font-semibold text-[#171717]">{user.full_name}</div>
              <div className="text-[11px] text-neutral-500 font-medium">{roleDisplay}</div>
            </div>
            <button
              type="button"
              onClick={() => void logout()}
              className="inline-flex items-center gap-1.5 rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-4 py-2 transition-colors cursor-pointer"
            >
              <LogOut className="w-3.5 h-3.5" />
              Sign out
            </button>
          </div>
        </div>

        {/* Mobile Nav Strip */}
        <div className="md:hidden bg-white border-b border-neutral-200 px-4 py-2 flex items-center gap-1 overflow-x-auto">
          {navItems
            .filter((item) => item.visible)
            .map((item) => {
              const isActive = activeTab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => onSelectTab(item.id)}
                  className={`shrink-0 px-3 py-1.5 rounded-full text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer ${
                    isActive
                      ? "bg-[#171717] text-white"
                      : "bg-neutral-100 text-neutral-600"
                  }`}
                >
                  {item.label}
                </button>
              );
            })}
        </div>
      </header>

      <main className="flex-1 max-w-7xl w-full mx-auto px-4 sm:px-6 lg:px-8 py-8">
        {children}
      </main>
    </div>
  );
};
