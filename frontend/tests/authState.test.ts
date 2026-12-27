import assert from "node:assert/strict";
import test from "node:test";
import {
  applyLoggedOut,
  applySessionExpired,
  extractAuthErrorDetail,
  fetchAuthStatus,
  INITIAL_AUTH_STATE,
  isStaleAuthEpoch,
  submitChangePassword,
  submitLogin,
  submitLogout,
  submitRegister,
  validateRegistrationInputs,
  type AuthStateSnapshot,
} from "../src/auth/authClient.ts";

test("validateRegistrationInputs rejects invalid email, short password, and mismatch", () => {
  assert.match(
    validateRegistrationInputs({
      email: "not-an-email",
      password: "StrongPassword!123",
      confirmPassword: "StrongPassword!123",
    }) ?? "",
    /valid email/i
  );
  assert.match(
    validateRegistrationInputs({
      email: "alice@example.com",
      password: "short",
      confirmPassword: "short",
    }) ?? "",
    /at least 10/i
  );
  assert.match(
    validateRegistrationInputs({
      email: "alice@example.com",
      password: "aaaaaaaaaa",
      confirmPassword: "aaaaaaaaaa",
    }) ?? "",
    /too weak/i
  );
  assert.match(
    validateRegistrationInputs({
      email: "alice@example.com",
      password: "StrongPassword!123",
      confirmPassword: "DifferentPassword!123",
    }) ?? "",
    /do not match/i
  );
  assert.equal(
    validateRegistrationInputs({
      email: "alice@example.com",
      password: "StrongPassword!123",
      confirmPassword: "StrongPassword!123",
    }),
    null
  );
});

test("applySessionExpired and applyLoggedOut clear user state cleanly", () => {
  const authed: AuthStateSnapshot = {
    ...INITIAL_AUTH_STATE,
    status: "authenticated",
    registrationEnabled: true,
    user: {
      id: 42,
      email: "alice@example.com",
      display_name: "Alice",
      role: "user",
      is_active: true,
    },
  };

  const expired = applySessionExpired(authed);
  assert.equal(expired.status, "session_expired");
  assert.equal(expired.user, null);
  assert.ok(expired.authError);
  assert.equal(expired.registrationEnabled, true);

  const loggedOut = applyLoggedOut(authed);
  assert.equal(loggedOut.status, "unauthenticated");
  assert.equal(loggedOut.user, null);
  assert.equal(loggedOut.authError, null);
});

test("isStaleAuthEpoch detects logout or account switch during in-flight requests", async () => {
  let currentEpoch = 1;
  const startedEpoch = currentEpoch;
  assert.equal(isStaleAuthEpoch(startedEpoch, currentEpoch), false);

  // Simulate delayed request while user logs out and User B logs in
  const delayedResponse = new Promise<string>((resolve) => {
    setTimeout(() => resolve("User A private plan"), 10);
  });
  currentEpoch += 1; // logout
  currentEpoch += 1; // User B login

  const payload = await delayedResponse;
  assert.equal(payload, "User A private plan");
  assert.equal(isStaleAuthEpoch(startedEpoch, currentEpoch), true);
});

test("extractAuthErrorDetail prefers backend detail and handles HTTP fallbacks", () => {
  assert.equal(
    extractAuthErrorDetail({ detail: "Duplicate email" }, 409, "Fallback"),
    "Duplicate email"
  );
  assert.match(
    extractAuthErrorDetail(null, 401, "Fallback"),
    /invalid credentials/i
  );
  assert.match(
    extractAuthErrorDetail(null, 429, "Fallback"),
    /too many attempts/i
  );
});

test("authClient requests use same-origin credentials and handle responses", async () => {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const origFetch = globalThis.fetch;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init });
    if (url === "/api/auth/status") {
      return new Response(
        JSON.stringify({
          authenticated: false,
          auth_configured: true,
          registration_enabled: false,
        }),
        { status: 200 }
      );
    }
    if (url === "/api/auth/register") {
      return new Response(
        JSON.stringify({ detail: "Public registration is disabled." }),
        { status: 403 }
      );
    }
    if (url === "/api/auth/login") {
      return new Response(
        JSON.stringify({
          authenticated: true,
          user: {
            id: 7,
            email: "alice@example.com",
            display_name: "Alice",
            role: "user",
            is_active: true,
          },
        }),
        { status: 200 }
      );
    }
    if (url === "/api/auth/change-password") {
      return new Response(JSON.stringify({ detail: "Current password is incorrect." }), {
        status: 401,
      });
    }
    if (url === "/api/auth/logout") {
      return new Response(JSON.stringify({ authenticated: false }), { status: 200 });
    }
    if (url === "/api/auth/logout-all") {
      return new Response(JSON.stringify({ detail: "Server error" }), { status: 500 });
    }
    return new Response("{}", { status: 404 });
  }) as typeof fetch;

  try {
    const st = await fetchAuthStatus();
    assert.equal(st.authenticated, false);
    assert.equal(st.auth_configured, true);
    assert.equal(st.registration_enabled, false);

    const reg = await submitRegister({
      email: "alice@example.com",
      password: "StrongPassword!123",
    });
    assert.equal(reg.ok, false);
    if (!reg.ok) assert.match(reg.error, /disabled/i);

    const login = await submitLogin({
      email: "alice@example.com",
      password: "StrongPassword!123",
    });
    assert.equal(login.ok, true);
    if (login.ok) assert.equal(login.user?.email, "alice@example.com");

    const pw = await submitChangePassword({
      current_password: "wrong",
      new_password: "NewStrongPassword!123",
    });
    assert.equal(pw.ok, false);
    if (!pw.ok) assert.equal(pw.status, 401);

    const lo = await submitLogout(false);
    assert.equal(lo.ok, true);

    const loAll = await submitLogout(true);
    assert.equal(loAll.ok, false);

    for (const c of calls) {
      assert.equal(c.init?.credentials, "same-origin");
    }
  } finally {
    globalThis.fetch = origFetch;
  }
});
