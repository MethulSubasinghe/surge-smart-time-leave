import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  BarChart3,
  Bell,
  CalendarDays,
  CalendarRange,
  ChevronDown,
  ClipboardCheck,
  Clock,
  FolderKanban,
  KeyRound,
  LayoutDashboard,
  LogOut,
  Settings,
  ShieldAlert,
  UserCog,
  Users,
} from "lucide-react";
import { useAuth } from "../../features/auth/AuthContext";
import { apiRequest } from "../api/client";
import { withReadableDates } from "../dates";
import type { Notification } from "../types";
import { SurgeLogo } from "./SurgeLogo";

export type NavTab =
  | "overview"
  | "users"
  | "projects"
  | "timesheet"
  | "leave"
  | "approvals"
  | "planning"
  | "reports"
  | "access_requests"
  | "audit_logs"
  | "settings"
  | "account";

interface LayoutProps {
  activeTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  children: React.ReactNode;
}

interface NavItem {
  id: NavTab;
  label: string;
  icon: React.ReactNode;
  visible: boolean;
}

// The desktop bar has room for this many tabs; a person's other tabs go under "More".
const BAR_TABS = 5;

export const Layout: React.FC<LayoutProps> = ({ activeTab, onSelectTab, children }) => {
  const { user, logout } = useAuth();
  if (!user) return null;

  const caps = user.capabilities;
  const canSeeDirectory = caps.can_view_full_directory || user.role === "manager";

  // In order of importance: a person's first BAR_TABS visible tabs stay in the bar.
  const allItems: NavItem[] = [
    {
      id: "overview",
      label: "Overview",
      icon: <LayoutDashboard className="w-4 h-4" />,
      visible: true,
    },
    {
      id: "projects",
      label: caps.can_approve_projects ? "Project Approvals" : "Projects",
      icon: <FolderKanban className="w-4 h-4" />,
      visible: caps.can_view_projects,
    },
    {
      id: "timesheet",
      label: "My timesheet",
      icon: <Clock className="w-4 h-4" />,
      // No capability for this yet: everyone but Leadership keeps a weekly timesheet.
      visible: user.role !== "leadership",
    },
    { id: "leave", label: "Leave", icon: <CalendarDays className="w-4 h-4" />, visible: true },
    {
      id: "approvals",
      label: "Approvals",
      icon: <ClipboardCheck className="w-4 h-4" />,
      // Role-based like the timesheet tab: PMs, sector managers and Leadership approve.
      visible: user.role !== "employee",
    },
    {
      id: "users",
      label: caps.can_manage_users ? "User Portal" : "Department Roster",
      icon: <Users className="w-4 h-4" />,
      visible: canSeeDirectory,
    },
    { id: "planning", label: "Planning", icon: <CalendarRange className="w-4 h-4" />, visible: caps.can_view_projects },
    {
      id: "reports",
      label: "Reports",
      icon: <BarChart3 className="w-4 h-4" />,
      visible: caps.can_export_payroll || caps.can_approve_projects, // HR: export. Leadership: utilisation.
    },
    {
      id: "access_requests",
      label: "Access requests",
      icon: <KeyRound className="w-4 h-4" />,
      visible: caps.can_review_access_requests,
    },
    {
      id: "audit_logs",
      label: "Security Audit",
      icon: <ShieldAlert className="w-4 h-4" />,
      visible: caps.can_view_audit_logs,
    },
    { id: "settings", label: "Settings", icon: <Settings className="w-4 h-4" />, visible: caps.can_edit_users }, // HR
    {
      id: "account",
      label: "Account & Security",
      icon: <UserCog className="w-4 h-4" />,
      visible: true,
    },
  ];
  const navItems = allItems.filter((item) => item.visible);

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
          <nav aria-label="Main" className="hidden lg:flex items-center xl:gap-1 h-full">
            {navItems.slice(0, BAR_TABS).map((item) => {
              const isActive = activeTab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  aria-current={isActive ? "page" : undefined}
                  onClick={() => onSelectTab(item.id)}
                  className={`relative h-full px-2.5 xl:px-3 inline-flex items-center gap-2 text-sm whitespace-nowrap font-medium transition-colors cursor-pointer ${
                    isActive
                      ? "text-[#171717]"
                      : "text-neutral-500 hover:text-[#171717]"
                  }`}
                >
                  <span className={`hidden xl:inline ${isActive ? "text-[#E91D27]" : "text-neutral-400"}`}>
                    {item.icon}
                  </span>
                  {item.label}
                  {isActive && (
                    <span className="absolute bottom-0 left-3 right-3 h-[2px] rounded-full bg-[#E91D27]" />
                  )}
                </button>
              );
            })}
            <MoreMenu items={navItems.slice(BAR_TABS)} activeTab={activeTab} onSelectTab={onSelectTab} />
          </nav>

          {/* Right: User Identity + Pill Logout CTA */}
          <div className="flex items-center gap-3">
            <NotificationBell
              onOpenLink={(link) => {
                const target = navItems.find((item) => item.id === link);
                if (target) onSelectTab(target.id);
              }}
            />
            <div className="hidden sm:block lg:hidden xl:block text-right leading-tight">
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
        <div className="lg:hidden bg-white border-b border-neutral-200 px-4 py-2 flex items-center gap-1 overflow-x-auto">
          {navItems.map((item) => {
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

const MoreMenu: React.FC<{
  items: NavItem[];
  activeTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
}> = ({ items, activeTab, onSelectTab }) => {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    const closeOutside = (e: Event) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    // On the document: Safari does not focus a clicked button, so the menu itself may get no key events.
    const closeOnEscape = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener("keydown", closeOnEscape);
    document.addEventListener("pointerdown", closeOutside);
    document.addEventListener("focusin", closeOutside); // Tab past the last item
    return () => {
      document.removeEventListener("keydown", closeOnEscape);
      document.removeEventListener("pointerdown", closeOutside);
      document.removeEventListener("focusin", closeOutside);
    };
  }, [open]);

  if (items.length === 0) return null;
  const isActive = items.some((item) => item.id === activeTab);

  return (
    <div ref={root} className="relative h-full">
      <button
        ref={button}
        type="button"
        aria-expanded={open}
        aria-controls="more-menu"
        aria-label={isActive ? "More, contains the current page" : undefined}
        onClick={() => setOpen(!open)}
        className={`relative h-full px-2.5 xl:px-3 inline-flex items-center gap-1 text-sm font-medium transition-colors cursor-pointer ${
          isActive ? "text-[#171717]" : "text-neutral-500 hover:text-[#171717]"
        }`}
      >
        More
        <ChevronDown className={`w-4 h-4 ${isActive ? "text-[#E91D27]" : "text-neutral-400"}`} />
        {isActive && <span className="absolute bottom-0 left-3 right-3 h-[2px] rounded-full bg-[#E91D27]" />}
      </button>
      {open && (
        <ul
          id="more-menu"
          className="absolute right-0 top-full mt-1 w-56 p-1.5 bg-white rounded-2xl border border-neutral-200 shadow-xl z-40"
        >
          {items.map((item) => (
            <li key={item.id}>
              <button
                type="button"
                aria-current={activeTab === item.id ? "page" : undefined}
                onClick={() => {
                  setOpen(false);
                  button.current?.focus();
                  onSelectTab(item.id);
                }}
                className={`w-full text-left px-3 py-2 rounded-xl inline-flex items-center gap-2 text-sm font-medium hover:bg-neutral-50 cursor-pointer ${
                  activeTab === item.id ? "text-[#171717]" : "text-neutral-600"
                }`}
              >
                <span className={activeTab === item.id ? "text-[#E91D27]" : "text-neutral-400"}>{item.icon}</span>
                {item.label}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};

const POLL_MS = 60_000;

const NotificationBell: React.FC<{ onOpenLink: (link: string) => void }> = ({ onOpenLink }) => {
  const [items, setItems] = useState<Notification[]>([]);
  const [open, setOpen] = useState(false);

  const load = useCallback(async () => {
    try {
      setItems(await apiRequest<Notification[]>("/api/notifications"));
    } catch {
      // Background poll: a failed refresh keeps the last list; a 401 already logs out via the client.
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  const unread = items.filter((n) => !n.read_at).length;

  const toggle = () => {
    if (!open) void load();
    setOpen(!open);
  };

  const select = async (n: Notification) => {
    setOpen(false);
    if (!n.read_at) {
      try {
        await apiRequest<Notification>(`/api/notifications/${n.id}/read`, { method: "POST" });
      } catch {
        // Still navigate; the next poll shows it unread again.
      }
      void load();
    }
    onOpenLink(n.link);
  };

  return (
    <div className="relative" onKeyDown={(e) => e.key === "Escape" && setOpen(false)}>
      <button
        type="button"
        aria-label={`Notifications, ${unread} unread`}
        aria-haspopup="true"
        aria-expanded={open}
        aria-controls="notification-panel"
        onClick={toggle}
        className="relative p-2 rounded-full text-neutral-500 hover:text-[#171717] hover:bg-neutral-100 cursor-pointer"
      >
        <Bell className="w-4 h-4" />
        {unread > 0 && (
          <span
            aria-hidden="true"
            className="absolute -top-0.5 -right-0.5 min-w-4 h-4 px-1 rounded-full bg-[#E91D27] text-white text-[10px] font-bold leading-4 text-center"
          >
            {unread > 9 ? "9+" : unread}
          </span>
        )}
      </button>
      {open && (
        <div
          id="notification-panel"
          className="absolute right-0 mt-2 w-80 max-h-96 overflow-y-auto bg-white rounded-2xl border border-neutral-200 shadow-xl z-40"
        >
          <div className="px-4 py-3 border-b border-neutral-100 text-xs font-bold text-[#171717]">Notifications</div>
          {items.length === 0 ? (
            <div className="px-4 py-6 text-center text-xs text-neutral-500">No notifications.</div>
          ) : (
            <ul className="divide-y divide-neutral-100">
              {items.map((n) => (
                <li key={n.id}>
                  <button
                    type="button"
                    onClick={() => void select(n)}
                    className={`w-full text-left px-4 py-3 text-xs hover:bg-neutral-50 focus:bg-neutral-50 focus:outline-none cursor-pointer ${
                      n.read_at ? "text-neutral-500" : "text-[#171717] font-semibold"
                    }`}
                  >
                    <span className="flex items-start gap-2">
                      {!n.read_at && <span className="mt-1 h-1.5 w-1.5 shrink-0 rounded-full bg-[#E91D27]" />}
                      <span>
                        {withReadableDates(n.message)}
                        {!n.read_at && <span className="sr-only"> (unread)</span>}
                        <span className="block mt-0.5 text-[11px] font-normal text-neutral-400">
                          {new Date(n.created_at).toLocaleString()}
                        </span>
                      </span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
};
