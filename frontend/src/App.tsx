import React, { useEffect, useState } from "react";
import { AuthProvider, useAuth } from "./features/auth/AuthContext";
import { LoginPage } from "./features/auth/LoginPage";
import { WorktoolsPage } from "./features/integrations/WorktoolsPage";
import { OverviewPage } from "./features/overview/OverviewPage";
import { ProjectsPage } from "./features/projects/ProjectsPage";
import { AuditLogPage } from "./features/security/AuditLogPage";
import { TimesheetsPage } from "./features/timesheets/TimesheetsPage";
import { AccountSecurityPage } from "./features/users/AccountSecurityPage";
import { UserManagementPage } from "./features/users/UserManagementPage";
import { Layout, type NavTab } from "./shared/components/Layout";

const AuthenticatedShell: React.FC = () => {
  const { user, loading } = useAuth();
  const [activeTab, setActiveTab] = useState<NavTab>("overview");

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.has("calendar_connected") || params.has("calendar_error")) {
      setActiveTab("account");
      return;
    }
    setActiveTab("overview");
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
      {activeTab === "timesheets" && <TimesheetsPage />}
      {activeTab === "users" && <UserManagementPage />}
      {activeTab === "projects" && <ProjectsPage />}
      {activeTab === "worktools" && <WorktoolsPage />}
      {activeTab === "audit_logs" && <AuditLogPage />}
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
