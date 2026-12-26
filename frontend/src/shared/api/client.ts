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

  const before = getStoredAccessToken();
  inFlightRefresh = (async () => {
    try {
      const res = await fetch("/api/auth/refresh", { method: "POST", credentials: "include" });
      if (!res.ok) {
        clearSessionTokens();
        return null;
      }
      const data = (await res.json()) as TokenResponse;
      // The person signed out, or in again, meanwhile. With no token before and none now, a session may be restored.
      if (getStoredAccessToken() !== before) {
        return null;
      }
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

interface AuthOptions {
  skipAuthRetry?: boolean;
}

/** The one place that signs a request, renews an expired token once and turns a refusal into an ApiError. */
async function apiFetch(path: string, options: RequestInit, { skipAuthRetry = false }: AuthOptions): Promise<Response> {
  const headers = new Headers(options.headers || {});
  // FormData needs the browser to set the multipart boundary itself.
  if (!headers.has("Content-Type") && options.body && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }

  const token = getStoredAccessToken();
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const send = () => fetch(path, { ...options, headers, credentials: "include" });
  let response = await send();

  if (response.status === 401 && !skipAuthRetry && !path.startsWith("/api/auth/login")) {
    const freshToken = await silentRefresh();
    if (freshToken) {
      headers.set("Authorization", `Bearer ${freshToken}`);
      response = await send();
    }
    if (response.status === 401) {
      unauthorizedHandler?.();
    }
  }

  if (!response.ok) {
    throw await parseError(response);
  }
  return response;
}

export async function apiRequest<T>(path: string, options: RequestInit = {}, auth: AuthOptions = {}): Promise<T> {
  const response = await apiFetch(path, options, auth);
  return response.status === 204 ? (undefined as T) : ((await response.json()) as T);
}

/** Saves the answer as a file under the name the server gives it, and returns that name. */
export async function apiDownload(path: string): Promise<string> {
  const response = await apiFetch(path, {}, {});
  const name = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") ?? "")?.[1] ?? "download";
  const link = document.createElement("a");
  link.href = URL.createObjectURL(await response.blob());
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 60_000); // some browsers read it after the click returns
  return name;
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
