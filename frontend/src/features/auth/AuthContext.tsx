import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import {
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
  login: (email: string, password: string) => Promise<void>;
  demoLogin: (email: string) => Promise<void>;
  logout: () => Promise<void>;
  logoutAll: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);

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

  const login = useCallback(async (email: string, password: string) => {
    const data = await apiRequest<TokenResponse>(
      "/api/auth/login",
      {
        method: "POST",
        body: JSON.stringify({ email, password }),
      },
      { skipAuthRetry: true }
    );
    setSessionTokens(data.access_token, data.refresh_token);
    setUser(data.user);
  }, []);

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
      value={{ user, loading, login, demoLogin, logout, logoutAll, refreshUser }}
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
