import React, { useEffect, useState } from "react";
import { AccessRequestsPage } from "./features/access/AccessRequestsPage";
import { ApprovalsPage } from "./features/approvals/ApprovalsPage";
import { AuthProvider, useAuth } from "./features/auth/AuthContext";
import { LoginPage } from "./features/auth/LoginPage";
import { LeavePage } from "./features/leave/LeavePage";
import { OverviewPage } from "./features/overview/OverviewPage";
import { PlanningPage } from "./features/planning/PlanningPage";
import { ProjectsPage } from "./features/projects/ProjectsPage";
import { ReportsPage } from "./features/reports/ReportsPage";
import { MyTimesheetPage } from "./features/timesheets/MyTimesheetPage";
import { AuditLogPage } from "./features/security/AuditLogPage";
import { SettingsPage } from "./features/settings/SettingsPage";
import { AccountSecurityPage } from "./features/users/AccountSecurityPage";
import { UserManagementPage } from "./features/users/UserManagementPage";
import { Layout, type NavTab } from "./shared/components/Layout";

// Back from "Connect GitHub / Jira": read once at load, because the account page clears the address bar.
let connectReturnPending = /[?&](connected|connect_error)=/.test(window.location.search);

const AuthenticatedShell: React.FC = () => {
  const { user, loading } = useAuth();
  const [activeTab, setActiveTab] = useState<NavTab>("overview");

  useEffect(() => {
    if (!user?.id) return;
    setActiveTab(connectReturnPending ? "account" : "overview");
    connectReturnPending = false;
  }, [user?.id]);

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#F7F7F8]">
        <div className="flex items-center gap-3 text-sm font-medium text-neutral-500">
          <span className="h-2.5 w-2.5 rounded-full bg-[#E91D27] animate-pulse" />
          Loading Surge workspace...
        </div>
      </div>
    );
  }

  if (!user) {
    return <LoginPage />;
  }

  return (
    <Layout activeTab={activeTab} onSelectTab={setActiveTab}>
      {activeTab === "overview" && <OverviewPage onNavigate={setActiveTab} />}
      {activeTab === "users" && <UserManagementPage />}
      {activeTab === "projects" && <ProjectsPage />}
      {activeTab === "timesheet" && <MyTimesheetPage />}
      {activeTab === "leave" && <LeavePage />}
      {activeTab === "approvals" && <ApprovalsPage />}
      {activeTab === "planning" && <PlanningPage />}
      {activeTab === "reports" && <ReportsPage />}
      {activeTab === "access_requests" && <AccessRequestsPage />}
      {activeTab === "audit_logs" && <AuditLogPage />}
      {activeTab === "settings" && <SettingsPage />}
      {activeTab === "account" && <AccountSecurityPage />}
    </Layout>
  );
};

export const App: React.FC = () => (
  <AuthProvider>
    <AuthenticatedShell />
  </AuthProvider>
);

export default App;
