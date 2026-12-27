export type AuthLifecycleStatus =
  | "initializing"
  | "unauthenticated"
  | "authenticated"
  | "session_expired";

export interface AuthUser {
  id: number | null;
  email: string | null;
  display_name: string;
  role: "owner" | "user";
  is_active: boolean;
}

export interface AuthStatusPayload {
  authenticated: boolean;
  auth_configured: boolean;
  registration_enabled: boolean;
}

export interface AuthStateSnapshot {
  status: AuthLifecycleStatus;
  authConfigured: boolean;
  registrationEnabled: boolean;
  user: AuthUser | null;
  authError: string | null;
  networkError: string | null;
}

export const INITIAL_AUTH_STATE: AuthStateSnapshot = {
  status: "initializing",
  authConfigured: true,
  registrationEnabled: false,
  user: null,
  authError: null,
  networkError: null,
};

export function extractAuthErrorDetail(
  body: unknown,
  statusCode: number,
  fallback: string
): string {
  if (body && typeof body === "object") {
    const detail = (body as { detail?: unknown }).detail;
    if (typeof detail === "string" && detail.trim()) {
      return detail;
    }
  }
  if (statusCode === 401) return "Invalid credentials or expired session.";
  if (statusCode === 403) return "This action is not permitted.";
  if (statusCode === 429) return "Too many attempts. Please wait a moment and try again.";
  return fallback;
}

export function applySessionExpired(
  prev: AuthStateSnapshot,
  message = "Your session has expired. Please sign in again."
): AuthStateSnapshot {
  if (prev.status !== "authenticated") {
    return prev;
  }
  return {
    ...prev,
    status: "session_expired",
    user: null,
    authError: message,
    networkError: null,
  };
}

export function applyLoggedOut(prev: AuthStateSnapshot): AuthStateSnapshot {
  return {
    ...prev,
    status: "unauthenticated",
    user: null,
    authError: null,
    networkError: null,
  };
}

export function isStaleAuthEpoch(
  startedEpoch: number,
  currentEpoch: number
): boolean {
  return startedEpoch !== currentEpoch;
}

export function validateRegistrationInputs(params: {
  email: string;
  password: string;
  confirmPassword: string;
}): string | null {
  const email = params.email.trim();
  if (!email || !email.includes("@") || !email.includes(".")) {
    return "Please enter a valid email address.";
  }
  if (params.password.length < 10) {
    return "Password must be at least 10 characters long.";
  }
  if (new Set(params.password).size < 3) {
    return "Password is too weak; avoid repeating the same character.";
  }
  if (params.password !== params.confirmPassword) {
    return "Passwords do not match.";
  }
  return null;
}

export async function fetchAuthStatus(): Promise<AuthStatusPayload> {
  const resp = await fetch("/api/auth/status", {
    credentials: "same-origin",
  });
  if (!resp.ok) {
    throw new Error(`HTTP ${resp.status}`);
  }
  const data = (await resp.json()) as Partial<AuthStatusPayload>;
  return {
    authenticated: Boolean(data.authenticated),
    auth_configured: data.auth_configured !== false,
    registration_enabled: Boolean(data.registration_enabled),
  };
}

export async function fetchCurrentUser(): Promise<AuthUser | null> {
  const resp = await fetch("/api/auth/me", {
    credentials: "same-origin",
  });
  if (resp.status === 401) {
    return null;
  }
  if (!resp.ok) {
    throw new Error(`HTTP ${resp.status}`);
  }
  return (await resp.json()) as AuthUser;
}

export async function submitLogin(payload: {
  email?: string;
  password: string;
}): Promise<{ ok: true; user: AuthUser | null } | { ok: false; error: string }> {
  const resp = await fetch("/api/auth/login", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await resp.json().catch(() => null);
  if (!resp.ok) {
    return {
      ok: false,
      error: extractAuthErrorDetail(body, resp.status, "Unable to sign in."),
    };
  }
  const user =
    body && typeof body === "object" && "user" in body
      ? ((body as { user?: AuthUser }).user ?? null)
      : null;
  return { ok: true, user };
}

export async function submitRegister(payload: {
  email: string;
  password: string;
  display_name?: string;
}): Promise<{ ok: true; user: AuthUser | null } | { ok: false; error: string }> {
  const resp = await fetch("/api/auth/register", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await resp.json().catch(() => null);
  if (!resp.ok) {
    return {
      ok: false,
      error: extractAuthErrorDetail(body, resp.status, "Unable to create account."),
    };
  }
  const user =
    body && typeof body === "object" && "user" in body
      ? ((body as { user?: AuthUser }).user ?? null)
      : null;
  return { ok: true, user };
}

export async function submitChangePassword(payload: {
  current_password: string;
  new_password: string;
}): Promise<{ ok: true; user: AuthUser | null } | { ok: false; status: number; error: string }> {
  const resp = await fetch("/api/auth/change-password", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const body = await resp.json().catch(() => null);
  if (!resp.ok) {
    return {
      ok: false,
      status: resp.status,
      error: extractAuthErrorDetail(body, resp.status, "Unable to change password."),
    };
  }
  const user =
    body && typeof body === "object" && "user" in body
      ? ((body as { user?: AuthUser }).user ?? null)
      : null;
  return { ok: true, user };
}

export async function submitLogout(
  allDevices = false
): Promise<{ ok: true } | { ok: false; error: string }> {
  const endpoint = allDevices ? "/api/auth/logout-all" : "/api/auth/logout";
  const resp = await fetch(endpoint, {
    method: "POST",
    credentials: "same-origin",
  });
  if (!resp.ok) {
    const body = await resp.json().catch(() => null);
    return {
      ok: false,
      error: extractAuthErrorDetail(
        body,
        resp.status,
        "Unable to sign out cleanly."
      ),
    };
  }
  return { ok: true };
}
