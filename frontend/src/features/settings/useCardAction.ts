import { useState } from "react";
import { ApiError } from "../../shared/api/client";

/** Busy, error and success state of one settings card. The action returns the success message. */
export const useCardAction = () => {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const run = async (action: () => Promise<string>, failMessage: string) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setNotice(await action());
    } catch (err) {
      setError(err instanceof ApiError && err.status < 500 ? err.detail : failMessage);
    } finally {
      setBusy(false);
    }
  };

  return { busy, error, notice, setError, setNotice, run };
};
