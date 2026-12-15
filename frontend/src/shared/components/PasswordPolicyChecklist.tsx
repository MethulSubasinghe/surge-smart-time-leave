import React from "react";
import { Check, Circle } from "lucide-react";

export interface PasswordRuleStatus {
  label: string;
  met: boolean;
}

export function evaluatePasswordPolicy(password: string): {
  rules: PasswordRuleStatus[];
  isValid: boolean;
} {
  const rules: PasswordRuleStatus[] = [
    { label: "At least 12 characters", met: password.length >= 12 },
    { label: "Uppercase letter (A–Z)", met: /[A-Z]/.test(password) },
    { label: "Lowercase letter (a–z)", met: /[a-z]/.test(password) },
    { label: "At least 1 number (0–9)", met: /\d/.test(password) },
    { label: "At least 1 symbol (!@#$...)", met: /[^A-Za-z0-9]/.test(password) },
  ];
  return { rules, isValid: rules.every((r) => r.met) };
}

export const PasswordPolicyChecklist: React.FC<{ password: string }> = ({ password }) => {
  const { rules } = evaluatePasswordPolicy(password);
  return (
    <ul className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 rounded-xl bg-[#FAFAFB] border border-neutral-200/80 p-3 text-[11px]">
      {rules.map((rule) => (
        <li
          key={rule.label}
          className={`flex items-center gap-1.5 font-medium ${
            rule.met ? "text-emerald-700" : "text-neutral-500"
          }`}
        >
          {rule.met ? (
            <Check className="w-3.5 h-3.5 text-emerald-600 shrink-0" />
          ) : (
            <Circle className="w-3 h-3 text-neutral-300 shrink-0" />
          )}
          {rule.label}
        </li>
      ))}
    </ul>
  );
};
