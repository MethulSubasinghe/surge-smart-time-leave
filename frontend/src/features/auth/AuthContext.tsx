import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import {
  ApiError,
  apiRequest,
  clearSessionTokens,
  getStoredAccessToken,
  registerUnauthorizedHandler,
  setSessionTokens,
} from "../../shared/api/client";
import type { TokenResponse, User } from "../../shared/types";

interface AuthContextValue {
  user: User | null;
  loading: boolean;
  authError: string | null;
  clearAuthError: () => void;
  demoLogin: (email: string) => Promise<void>;
  logout: () => Promise<void>;
  logoutAll: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [authError, setAuthError] = useState<string | null>(null);

  const clearAuthError = useCallback(() => {
    setAuthError(null);
  }, []);

  const handleForceLogout = useCallback(() => {
    clearSessionTokens();
    setUser(null);
  }, []);

  useEffect(() => {
    registerUnauthorizedHandler(handleForceLogout);
  }, [handleForceLogout]);

  const refreshUser = useCallback(async () => {
    const me = await apiRequest<User>("/api/auth/me");
    setUser(me);
  }, []);

  useEffect(() => {
    const bootstrap = async () => {
      const params = new URLSearchParams(window.location.search);
      const googleCode = params.get("google_code");
      const callbackError = params.get("auth_error");

      if (googleCode || callbackError) {
        params.delete("google_code");
        params.delete("auth_error");
        const cleanQuery = params.toString();
        const cleanUrl = `${window.location.pathname}${cleanQuery ? `?${cleanQuery}` : ""}${window.location.hash}`;
        window.history.replaceState({}, document.title, cleanUrl);
      }

      if (callbackError) {
        clearSessionTokens();
        setUser(null);
        setAuthError(callbackError);
        setLoading(false);
        return;
      }

      if (googleCode) {
        try {
          const data = await apiRequest<TokenResponse>(
            "/api/auth/google/exchange",
            {
              method: "POST",
              body: JSON.stringify({ code: googleCode }),
            },
            { skipAuthRetry: true }
          );
          setSessionTokens(data.access_token, data.refresh_token);
          setUser(data.user);
          setAuthError(null);
        } catch (err) {
          clearSessionTokens();
          setUser(null);
          setAuthError(
            err instanceof ApiError
              ? err.detail
              : "Google sign-in could not be completed. Please try again."
          );
        } finally {
          setLoading(false);
        }
        return;
      }

      const token = getStoredAccessToken();
      if (!token) {
        setLoading(false);
        return;
      }
      try {
        await refreshUser();
      } catch {
        clearSessionTokens();
        setUser(null);
      } finally {
        setLoading(false);
      }
    };
    void bootstrap();
  }, [refreshUser]);

  const demoLogin = useCallback(async (email: string) => {
    const data = await apiRequest<TokenResponse>(
      "/api/auth/demo-login",
      {
        method: "POST",
        body: JSON.stringify({ email }),
      },
      { skipAuthRetry: true }
    );
    setSessionTokens(data.access_token, data.refresh_token);
    setUser(data.user);
    setAuthError(null);
  }, []);

  const logout = useCallback(async () => {
    try {
      const fallback = sessionStorage.getItem("surge_refresh_fallback");
      await apiRequest(
        "/api/auth/logout",
        {
          method: "POST",
          body: JSON.stringify(fallback ? { refresh_token: fallback } : {}),
        },
        { skipAuthRetry: true }
      );
    } catch {
      // Clear local session regardless of network/token state
    } finally {
      clearSessionTokens();
      setUser(null);
    }
  }, []);

  const logoutAll = useCallback(async () => {
    try {
      await apiRequest("/api/auth/logout-all", { method: "POST" });
    } finally {
      clearSessionTokens();
      setUser(null);
    }
  }, []);

  return (
    <AuthContext.Provider
      value={{ user, loading, authError, clearAuthError, demoLogin, logout, logoutAll, refreshUser }}
    >
      {children}
    </AuthContext.Provider>
  );
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within AuthProvider");
  }
  return ctx;
}
