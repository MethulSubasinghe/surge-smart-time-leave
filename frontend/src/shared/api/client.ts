import type { TokenResponse } from "../types";

const ACCESS_TOKEN_KEY = "surge_access_token";
// The refresh token lives only in the httpOnly cookie the backend sets on /api/auth.

export class ApiError extends Error {
  status: number;
  detail: string;
  body: unknown; // raw `detail` from the server, e.g. the submit 422's per-day flags

  constructor(status: number, detail: string, body?: unknown) {
    super(detail);
    this.status = status;
    this.detail = detail;
    this.body = body;
  }
}

export function getStoredAccessToken(): string | null {
  return sessionStorage.getItem(ACCESS_TOKEN_KEY);
}

export function setSessionTokens(accessToken: string): void {
  sessionStorage.setItem(ACCESS_TOKEN_KEY, accessToken);
}

export function clearSessionTokens(): void {
  sessionStorage.removeItem(ACCESS_TOKEN_KEY);
}

let inFlightRefresh: Promise<string | null> | null = null;
let unauthorizedHandler: (() => void) | null = null;

export function registerUnauthorizedHandler(cb: () => void): void {
  unauthorizedHandler = cb;
}

async function silentRefresh(): Promise<string | null> {
  if (inFlightRefresh) {
    return inFlightRefresh;
  }

  inFlightRefresh = (async () => {
    try {
      const res = await fetch("/api/auth/refresh", { method: "POST", credentials: "include" });
      if (!res.ok) {
        clearSessionTokens();
        return null;
      }
      const data = (await res.json()) as TokenResponse;
      setSessionTokens(data.access_token);
      return data.access_token;
    } catch {
      clearSessionTokens();
      return null;
    } finally {
      inFlightRefresh = null;
    }
  })();

  return inFlightRefresh;
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  { skipAuthRetry = false }: { skipAuthRetry?: boolean } = {}
): Promise<T> {
  const headers = new Headers(options.headers || {});
  // FormData needs the browser to set the multipart boundary itself.
  if (!headers.has("Content-Type") && options.body && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }

  const token = getStoredAccessToken();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const response = await fetch(path, {
    ...options,
    headers,
    credentials: "include",
  });

  if (response.status === 401 && !skipAuthRetry && !path.startsWith("/api/auth/login")) {
    const freshToken = await silentRefresh();
    if (freshToken) {
      headers.set("Authorization", `Bearer ${freshToken}`);
      const retry = await fetch(path, {
        ...options,
        headers,
        credentials: "include",
      });
      if (retry.ok) {
        return (await retry.json()) as T;
      }
      const retryErr = await parseError(retry);
      if (retry.status === 401 && unauthorizedHandler) {
        unauthorizedHandler();
      }
      throw retryErr;
    }
    if (unauthorizedHandler) {
      unauthorizedHandler();
    }
  }

  if (!response.ok) {
    throw await parseError(response);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

async function parseError(response: Response): Promise<ApiError> {
  const fallback = `Request failed (${response.status})`;
  let detail: unknown;
  try {
    detail = (await response.json())?.detail;
  } catch {
    return new ApiError(response.status, fallback);
  }
  if (typeof detail === "string") {
    return new ApiError(response.status, detail, detail);
  }
  if (Array.isArray(detail) && detail[0]?.msg) {
    // FastAPI 422: one message per problem field; model-level checks have loc ["body"].
    const messages = detail.map((d: { loc?: unknown[]; msg: unknown }) => {
      const field = d.loc?.[d.loc.length - 1];
      const msg = String(d.msg).replace(/^Value error, /, "");
      return field && field !== "body" ? `${String(field).replace(/_/g, " ")}: ${msg}` : msg;
    });
    return new ApiError(response.status, messages.join(" "), detail);
  }
  const message = (detail as { message?: unknown } | null)?.message;
  return new ApiError(response.status, typeof message === "string" ? message : fallback, detail);
}
