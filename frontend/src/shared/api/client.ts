import type { TokenResponse } from "../types";

const ACCESS_TOKEN_KEY = "surge_access_token";
const REFRESH_TOKEN_KEY = "surge_refresh_fallback";

export class ApiError extends Error {
  status: number;
  detail: string;
  payload?: Record<string, unknown>;

  constructor(status: number, detail: string, payload?: Record<string, unknown>) {
    super(detail);
    this.status = status;
    this.detail = detail;
    this.payload = payload;
  }
}

export function getStoredAccessToken(): string | null {
  return sessionStorage.getItem(ACCESS_TOKEN_KEY);
}

export function setSessionTokens(accessToken: string, refreshToken?: string): void {
  sessionStorage.setItem(ACCESS_TOKEN_KEY, accessToken);
  if (refreshToken) {
    sessionStorage.setItem(REFRESH_TOKEN_KEY, refreshToken);
  }
}

export function clearSessionTokens(): void {
  sessionStorage.removeItem(ACCESS_TOKEN_KEY);
  sessionStorage.removeItem(REFRESH_TOKEN_KEY);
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
      const fallback = sessionStorage.getItem(REFRESH_TOKEN_KEY);
      const res = await fetch("/api/auth/refresh", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(fallback ? { refresh_token: fallback } : {}),
      });
      if (!res.ok) {
        clearSessionTokens();
        return null;
      }
      const data = (await res.json()) as TokenResponse;
      setSessionTokens(data.access_token, data.refresh_token);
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
  if (!headers.has("Content-Type") && options.body) {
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
      throw new ApiError(retry.status, retryErr.message, retryErr.payload);
    }
    if (unauthorizedHandler) {
      unauthorizedHandler();
    }
  }

  if (!response.ok) {
    const parsed = await parseError(response);
    throw new ApiError(response.status, parsed.message, parsed.payload);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

async function parseError(
  response: Response
): Promise<{ message: string; payload?: Record<string, unknown> }> {
  try {
    const body = await response.json();
    if (typeof body?.detail === "string") {
      return { message: body.detail };
    }
    if (body?.detail && typeof body.detail === "object" && !Array.isArray(body.detail)) {
      const obj = body.detail as Record<string, unknown>;
      return {
        message: typeof obj.message === "string" ? obj.message : `Request failed (${response.status})`,
        payload: obj,
      };
    }
    if (Array.isArray(body?.detail) && body.detail[0]?.msg) {
      return { message: String(body.detail[0].msg) };
    }
    return { message: `Request failed (${response.status})` };
  } catch {
    return { message: `Request failed (${response.status})` };
  }
}
