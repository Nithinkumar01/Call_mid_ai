import { useQueryClient } from "@tanstack/react-query";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import { configureAuth } from "../services/api";
import { authApi, meApi, type RegisterInput } from "../services/auth";
import type { Me } from "../types/auth";
import { getAccessToken, refreshAccessToken, setAccessToken } from "./session";

type Status = "loading" | "authenticated" | "anonymous";

export interface AuthState {
  status: Status;
  user: Me | null;
  /** Shown on the sign-in page after the session ended on its own (e.g. revoked elsewhere). */
  notice: string | null;
  login(email: string, password: string): Promise<void>;
  register(input: RegisterInput): Promise<void>;
  /** Ends this session; with `everywhere`, every session of the account. */
  logout(options?: { everywhere?: boolean }): Promise<void>;
  reloadUser(): Promise<void>;
  can(permission: string): boolean;
}

const AuthContext = createContext<AuthState | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<Status>("loading");
  const [user, setUser] = useState<Me | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const started = useRef(false);

  const endSession = useCallback(
    (message: string | null) => {
      setAccessToken(null);
      setUser(null);
      setStatus("anonymous");
      setNotice(message);
      queryClient.clear(); // never show one user's cached data to the next
    },
    [queryClient],
  );

  useEffect(() => {
    configureAuth({
      getAccessToken,
      refresh: refreshAccessToken,
      onSessionEnded: () => endSession("Your session has ended. Please sign in again."),
    });
    return () => configureAuth(null);
  }, [endSession]);

  const loadUser = useCallback(async () => {
    const me = await meApi.get();
    setUser(me);
    setStatus("authenticated");
    setNotice(null);
  }, []);

  // On first load, restore the session from the refresh cookie (if any).
  useEffect(() => {
    if (started.current) return; // StrictMode runs effects twice in development
    started.current = true;
    void (async () => {
      try {
        if ((await refreshAccessToken()) === null) {
          setStatus("anonymous");
          return;
        }
        await loadUser();
      } catch {
        setStatus("anonymous");
      }
    })();
  }, [loadUser]);

  const login = useCallback(
    async (email: string, password: string) => {
      const tokens = await authApi.login(email, password);
      setAccessToken(tokens.access_token);
      await loadUser();
    },
    [loadUser],
  );

  const register = useCallback(
    async (input: RegisterInput) => {
      const tokens = await authApi.register(input);
      setAccessToken(tokens.access_token);
      await loadUser();
    },
    [loadUser],
  );

  const logout = useCallback(
    async (options: { everywhere?: boolean } = {}) => {
      try {
        if (options.everywhere) await authApi.logoutAll();
        await authApi.logout();
      } finally {
        endSession(null);
      }
    },
    [endSession],
  );

  const value = useMemo<AuthState>(
    () => ({
      status,
      user,
      notice,
      login,
      register,
      logout,
      reloadUser: loadUser,
      can: (permission) => user?.permissions.includes(permission) ?? false,
    }),
    [status, user, notice, login, register, logout, loadUser],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components -- hook belongs with its provider
export function useAuth(): AuthState {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside <AuthProvider>");
  return value;
}
