import React from "react";
import { importFailure, RECOVERY, whenLabel } from "../../shared/sources";
import type { SourceInfo } from "../../shared/types";

/** When a source last sent something, and what the person can do when it does not work (US19). */
export const SourceHealth: React.FC<{ src: SourceInfo }> = ({ src }) => {
  const isFile = src.source === "calendar";
  const failure = isFile ? importFailure(src) : null;
  return (
    <>
      <dd className="text-neutral-600">
        <span className="font-semibold">{isFile ? "Last file import:" : "Last activity received:"}</span>{" "}
        {src.last_import_at ? whenLabel(src.last_import_at) : isFile ? "never" : "none yet"}
      </dd>
      {!isFile && src.enabled && src.connected && (
        <dd className="text-neutral-500">It arrives by itself when you work there. A quiet period is not an error.</dd>
      )}
      {failure && (
        <dd className="rounded-xl bg-red-50 border border-red-200 p-3 text-red-700">
          <span className="font-semibold">
            The last file import failed{src.last_attempt_at && ` (${whenLabel(src.last_attempt_at)})`}.
          </span>{" "}
          {failure}
          {src.enabled && " Import files on My timesheet."}
        </dd>
      )}
      {!failure && src.recovery_action && (
        <dd className="text-[#171717]">
          <span className="font-semibold">What to do:</span>{" "}
          {!src.enabled && "Collection is off, so nothing is kept. "}
          {RECOVERY[src.recovery_action]}
        </dd>
      )}
    </>
  );
};
