import React from "react";
import { BarChart3 } from "lucide-react";
import { useAuth } from "../auth/AuthContext";
import { ExportView } from "./ExportView";
import { UtilisationView } from "./UtilisationView";

export const ReportsPage: React.FC = () => {
  const { user } = useAuth();
  return (
    <div className="space-y-6">
      <div className="bg-white rounded-2xl border border-neutral-200/90 p-6 sm:p-7 flex items-start gap-4">
        <span className="w-1.5 self-stretch rounded-full bg-[#E91D27] shrink-0" />
        <div>
          <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-[0.14em] text-[#E91D27] mb-1">
            <BarChart3 className="w-3.5 h-3.5" />
            Approved time and leave
          </div>
          <h1 className="font-display text-2xl font-extrabold text-[#171717]">Reports</h1>
        </div>
      </div>
      {user?.capabilities.can_export_payroll && <ExportView />}
      {user?.capabilities.can_approve_projects && <UtilisationView />}
    </div>
  );
};
