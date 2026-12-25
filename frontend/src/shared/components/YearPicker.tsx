import React from "react";
import { thisAndNextYear } from "../dates";

/** This year and next. The caller names it, with a fieldset legend. */
export const YearPicker: React.FC<{ year: number; onChange: (year: number) => void }> = ({ year, onChange }) => (
  <div className="inline-flex gap-1 rounded-full bg-neutral-100 p-1">
    {thisAndNextYear().map((y) => (
      <button
        key={y}
        type="button"
        aria-pressed={y === year}
        onClick={() => onChange(y)}
        className={`rounded-full px-4 py-1.5 text-xs font-semibold tabular-nums cursor-pointer transition-colors ${
          y === year ? "bg-[#171717] text-white" : "text-neutral-600 hover:text-[#171717]"
        }`}
      >
        {y}
      </button>
    ))}
  </div>
);
