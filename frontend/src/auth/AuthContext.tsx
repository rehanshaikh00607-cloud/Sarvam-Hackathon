import {
  createContext,
  ReactNode,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import {
  applyLoggedOut,
  applySessionExpired,
  AuthStateSnapshot,
  fetchAuthStatus,
  fetchCurrentUser,
  INITIAL_AUTH_STATE,
  submitChangePassword,
  submitLogin,
  submitLogout,
  submitRegister,
} from "./authClient";

interface AuthContextValue extends AuthStateSnapshot {
  refreshAuth: () => Promise<void>;
  loginWithCredentials: (payload: {
    email?: string;
    password: string;
  }) => Promise<boolean>;
  registerAccount: (payload: {
    email: string;
    password: string;
    display_name?: string;
  }) => Promise<boolean>;
  changePassword: (payload: {
    current_password: string;
    new_password: string;
  }) => Promise<{ ok: boolean; error?: string }>;
  logout: () => Promise<{ ok: boolean; error?: string }>;
  logoutAll: () => Promise<{ ok: boolean; error?: string }>;
  notifySessionExpired: () => void;
  clearAuthError: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthStateSnapshot>(INITIAL_AUTH_STATE);
  const initInFlightRef = useRef<Promise<void> | null>(null);

  const refreshAuth = useCallback(async () => {
    if (initInFlightRef.current) {
      return initInFlightRef.current;
    }

    const task = (async () => {
      try {
        const statusData = await fetchAuthStatus();
        if (!statusData.authenticated) {
          setState((prev) => ({
            status:
              prev.status === "authenticated"
                ? "session_expired"
                : prev.status === "session_expired"
                ? "session_expired"
                : "unauthenticated",
            authConfigured: statusData.auth_configured,
            registrationEnabled: statusData.registration_enabled,
            user: null,
            authError: prev.authError,
            networkError: null,
          }));
          return;
        }

        const profile = await fetchCurrentUser();
        if (profile === null) {
          setState({
            status: "session_expired",
            authConfigured: statusData.auth_configured,
            registrationEnabled: statusData.registration_enabled,
            user: null,
            authError: "Your session has expired. Please sign in again.",
            networkError: null,
          });
          return;
        }

        setState({
          status: "authenticated",
          authConfigured: statusData.auth_configured,
          registrationEnabled: statusData.registration_enabled,
          user: profile,
          authError: null,
          networkError: null,
        });
      } catch {
        setState((prev) => ({
          ...prev,
          status: prev.status === "initializing" ? "unauthenticated" : prev.status,
          networkError: "Unable to reach DOIT AI authentication service.",
        }));
      } finally {
        initInFlightRef.current = null;
      }
    })();

    initInFlightRef.current = task;
    return task;
  }, []);

  useEffect(() => {
    void refreshAuth();
  }, [refreshAuth]);

  const loginWithCredentials = useCallback(
    async (payload: { email?: string; password: string }) => {
      setState((prev) => ({ ...prev, authError: null, networkError: null }));
      try {
        const result = await submitLogin(payload);
        if (!result.ok) {
          setState((prev) => ({ ...prev, authError: result.error }));
          return false;
        }
        const profile = result.user ?? (await fetchCurrentUser());
        setState((prev) => ({
          ...prev,
          status: "authenticated",
          user: profile,
          authError: null,
          networkError: null,
        }));
        return true;
      } catch {
        setState((prev) => ({
          ...prev,
          networkError: "Unable to reach the DOIT AI backend.",
        }));
        return false;
      }
    },
    []
  );

  const registerAccount = useCallback(
    async (payload: {
      email: string;
      password: string;
      display_name?: string;
    }) => {
      setState((prev) => ({ ...prev, authError: null, networkError: null }));
      try {
        const result = await submitRegister(payload);
        if (!result.ok) {
          setState((prev) => ({ ...prev, authError: result.error }));
          return false;
        }
        const profile = result.user ?? (await fetchCurrentUser());
        setState((prev) => ({
          ...prev,
          status: "authenticated",
          user: profile,
          authError: null,
          networkError: null,
        }));
        return true;
      } catch {
        setState((prev) => ({
          ...prev,
          networkError: "Unable to reach the DOIT AI backend.",
        }));
        return false;
      }
    },
    []
  );

  const changePassword = useCallback(
    async (payload: { current_password: string; new_password: string }) => {
      try {
        const res = await submitChangePassword(payload);
        if (!res.ok) {
          if (res.status === 401 && res.error.toLowerCase().includes("authentication")) {
            setState((prev) => applySessionExpired(prev));
          }
          return { ok: false, error: res.error };
        }
        if (res.user) {
          setState((prev) => ({ ...prev, user: res.user }));
        }
        return { ok: true };
      } catch {
        return { ok: false, error: "Unable to reach the DOIT AI backend." };
      }
    },
    []
  );

  const logout = useCallback(async () => {
    try {
      const res = await submitLogout(false);
      if (!res.ok) {
        setState((prev) => ({ ...prev, authError: res.error }));
        return { ok: false, error: res.error };
      }
      setState((prev) => applyLoggedOut(prev));
      return { ok: true };
    } catch {
      const msg = "Unable to reach DOIT AI to sign out.";
      setState((prev) => ({ ...prev, networkError: msg }));
      return { ok: false, error: msg };
    }
  }, []);

  const logoutAll = useCallback(async () => {
    try {
      const res = await submitLogout(true);
      if (!res.ok) {
        setState((prev) => ({ ...prev, authError: res.error }));
        return { ok: false, error: res.error };
      }
      setState((prev) => applyLoggedOut(prev));
      return { ok: true };
    } catch {
      const msg = "Unable to reach DOIT AI to sign out all devices.";
      setState((prev) => ({ ...prev, networkError: msg }));
      return { ok: false, error: msg };
    }
  }, []);

  const notifySessionExpired = useCallback(() => {
    setState((prev) => applySessionExpired(prev));
  }, []);

  const clearAuthError = useCallback(() => {
    setState((prev) => ({ ...prev, authError: null, networkError: null }));
  }, []);

  return (
    <AuthContext.Provider
      value={{
        ...state,
        refreshAuth,
        loginWithCredentials,
        registerAccount,
        changePassword,
        logout,
        logoutAll,
        notifySessionExpired,
        clearAuthError,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return ctx;
}
