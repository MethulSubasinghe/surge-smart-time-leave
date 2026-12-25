import React, { useLayoutEffect, useRef, useState } from "react";
import { buttonClass, inputClass, labelClass } from "../settings/SettingsCard";

interface Props {
  title: string;
  about: string;
  label: string;
  help: string;
  submitLabel: string;
  busy: boolean;
  error: string | null;
  optional?: boolean; // the reason may stay empty
  blocked?: boolean; // something in children is still missing
  children?: React.ReactNode; // more fields, above the reason
  onSubmit: (reason: string) => void;
  onClose: () => void;
}

/** Asks for the reason of a leave action. A native dialog: it keeps the focus inside and gives it back. */
export const ReasonDialog: React.FC<Props> = ({
  title, about, label, help, submitLabel, busy, error, optional = false, blocked = false, children, onSubmit, onClose,
}) => {
  const dialog = useRef<HTMLDialogElement>(null);
  const [reason, setReason] = useState("");
  const trimmed = reason.trim();
  const ready = !busy && !blocked && (optional || trimmed.length >= 3);

  useLayoutEffect(() => {
    const el = dialog.current!;
    el.showModal();
    return () => el.close();
  }, []);

  return (
    <dialog
      ref={dialog}
      aria-labelledby="leave-reason-title"
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onClose();
      }}
      className="m-auto bg-white rounded-2xl border border-neutral-200 max-w-md w-[calc(100%-2rem)] p-6 shadow-xl backdrop:bg-black/40"
    >
      <h2 id="leave-reason-title" className="font-display text-lg font-bold text-[#171717]">{title}</h2>
      <p className="mt-3 rounded-xl bg-[#F7F7F8] border border-neutral-200 p-3.5 text-xs text-neutral-700">{about}</p>
      {error && (
        <div role="alert" className="mt-4 rounded-xl bg-red-50 border border-red-200 p-3 text-xs text-[#E91D27]">{error}</div>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (ready) onSubmit(trimmed);
        }}
        className="mt-4 space-y-4"
      >
        {children}
        <label className={labelClass}>
          {label}
          <textarea
            rows={3}
            required={!optional}
            maxLength={500}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            className={inputClass}
          />
          <span className="block font-normal text-neutral-500 mt-1">{help}</span>
        </label>
        <div className="flex flex-wrap items-center justify-end gap-2">
          <button
            type="button"
            disabled={busy}
            onClick={onClose}
            className="rounded-full border border-neutral-200 px-4 py-2 text-xs font-semibold text-neutral-600 hover:bg-neutral-50 cursor-pointer disabled:opacity-50"
          >
            Cancel
          </button>
          <button type="submit" disabled={!ready} className={buttonClass}>
            {busy ? "Saving..." : submitLabel}
          </button>
        </div>
      </form>
    </dialog>
  );
};
