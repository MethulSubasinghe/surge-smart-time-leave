import React, { useEffect, useRef } from "react";

export const labelClass = "block text-xs font-semibold text-neutral-700";
export const inputClass =
  "mt-1 w-full rounded-xl border border-neutral-200 bg-white px-3 py-2 text-xs font-normal focus:outline-none focus:border-[#171717]";
export const buttonClass =
  "rounded-full bg-[#171717] hover:bg-[#E91D27] text-white text-xs font-semibold px-5 py-2.5 transition-colors cursor-pointer disabled:opacity-50 disabled:hover:bg-[#171717] disabled:cursor-not-allowed";
export const smallButton =
  "rounded-full border border-neutral-200 px-2.5 py-1 text-[11px] font-semibold text-neutral-700 hover:border-[#171717] hover:text-[#171717] transition cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed";

interface SettingsCardProps {
  id: string;
  title: string;
  help: React.ReactNode;
  error: string | null;
  notice: string | null;
  wide?: boolean;
  focusNotice?: boolean; // for actions whose button is gone afterwards, or the keyboard focus would be lost
  children: React.ReactNode;
}

export const SettingsCard: React.FC<SettingsCardProps> = ({ id, title, help, error, notice, wide, focusNotice, children }) => {
  const result = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (focusNotice && notice) result.current?.focus();
  }, [focusNotice, notice]);

  return (
    <section aria-labelledby={id} className={`bg-white rounded-2xl border border-neutral-200/90 p-6 space-y-4 ${wide ? "" : "max-w-3xl"}`}>
      <div>
        <h2 id={id} className="font-display text-base font-bold text-[#171717]">{title}</h2>
        <p className="text-xs text-neutral-500 mt-1">{help}</p>
      </div>
      {error && (
        <div role="alert" className="rounded-xl bg-red-50 border border-red-200 p-3 text-xs text-[#E91D27]">{error}</div>
      )}
      {notice && (
        <div ref={result} tabIndex={-1} role="status" className="rounded-xl bg-emerald-50 border border-emerald-200 p-3 text-xs text-emerald-800">{notice}</div>
      )}
      {children}
    </section>
  );
};
