import React, { useEffect, useRef, useState } from "react";
import { ApiError, apiRequest } from "../../shared/api/client";
import { dateRange } from "../../shared/dates";
import { LEAVE_PART_LABELS } from "../../shared/leave";
import type { LeaveInterpretation, LeaveType } from "../../shared/types";
import { buttonClass, inputClass, labelClass } from "../settings/SettingsCard";
import type { LeaveForm } from "./LeaveRequestForm";

const EXAMPLES = [
  "annual leave next Friday afternoon",
  "sick tomorrow morning",
  "unpaid leave from next Monday to next Wednesday",
  "annual leave next Tuesday from 2pm",
];

// Only what was understood. Dates belong together, and so do a part and its times: a new one never joins an old one.
// Without a date the part says nothing: the server answers "full" when the sentence names none.
const toForm = (r: LeaveInterpretation): Partial<LeaveForm> => ({
  ...(r.type_id && { type_id: r.type_id }),
  ...(r.start_date && { start_date: r.start_date, end_date: r.end_date ?? "" }),
  ...(r.start_date && r.part && { part: r.part, start_time: r.start_time?.slice(0, 5) ?? "", end_time: r.end_time?.slice(0, 5) ?? "" }),
});

const summary = (r: LeaveInterpretation, types: LeaveType[]) => {
  const times = r.start_time && r.end_time && `${r.start_time.slice(0, 5)} to ${r.end_time.slice(0, 5)}`;
  return [
    types.find((t) => t.id === r.type_id)?.name,
    r.start_date && dateRange(r.start_date, r.end_date ?? r.start_date),
    r.start_date && r.start_date === r.end_date && (times || (r.part && r.part !== "custom" && LEAVE_PART_LABELS[r.part].toLowerCase())),
  ].filter(Boolean).join(", ");
};

/** Fills the request form from one sentence. It never sends a request. */
export const DescribeLeave: React.FC<{
  types: LeaveType[];
  disabled: boolean;
  onUnderstood: (changes: Partial<LeaveForm>) => void;
}> = ({ types, disabled, onUnderstood }) => {
  const [text, setText] = useState("");
  const [reading, setReading] = useState(false);
  const [result, setResult] = useState<LeaveInterpretation | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Goes up each time `disabled` changes (sending starts or ends) and when this box goes away: an answer to an
  // older turn comes too late.
  const turn = useRef(0);
  useEffect(() => () => void turn.current++, [disabled]);

  const read = async (e: React.FormEvent) => {
    e.preventDefault();
    if (reading || disabled || !text.trim()) return;
    const asked = turn.current;
    setReading(true);
    setResult(null);
    setError(null);
    try {
      const answer = await apiRequest<LeaveInterpretation>("/api/leave/interpret", {
        method: "POST",
        body: JSON.stringify({ text: text.trim() }),
      });
      if (turn.current !== asked) return;
      setResult(answer);
      onUnderstood(toForm(answer));
    } catch (err) {
      if (turn.current !== asked) return;
      setError(err instanceof ApiError && err.status < 500 ? err.detail : "This did not work. Please fill in the form yourself.");
    } finally {
      setReading(false);
    }
  };

  const understood = result && summary(result, types);

  return (
    <form onSubmit={read} className="rounded-xl border border-neutral-200 p-4 space-y-2 text-xs text-neutral-700">
      <label className={labelClass} htmlFor="describe-leave">Describe your leave in your own words</label>
      <div className="flex flex-col sm:flex-row gap-2 sm:items-center">
        <input
          id="describe-leave"
          type="text"
          maxLength={300}
          autoComplete="off"
          aria-describedby="describe-leave-examples"
          value={text}
          readOnly={reading}
          onChange={(e) => {
            setText(e.target.value);
            setResult(null);
            setError(null);
          }}
          className={`${inputClass} sm:mt-0`}
        />
        <button type="submit" disabled={reading || disabled || !text.trim()} className={`${buttonClass} shrink-0 self-start`}>
          {reading ? "Reading..." : "Fill in the form"}
        </button>
      </div>
      <p id="describe-leave-examples" className="text-neutral-500">
        For example: {EXAMPLES.map((x) => `“${x}”`).join(", ")}. Dates such as “12 January” work too. “Next
        Friday” is the Friday of next week. Nothing is sent: you check the form below first.
      </p>
      <div aria-live="polite" className="space-y-1">
        {understood && <p className="font-semibold text-[#171717]">Understood: {understood}.</p>}
        {result?.question && <p className="font-semibold text-amber-800">{result.question}</p>}
        {error && <p className="text-[#E91D27]">{error}</p>}
      </div>
    </form>
  );
};
