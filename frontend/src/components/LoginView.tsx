import { FormEvent, useState } from "react";
import { Eye, EyeOff, Lock, Mail, ShieldCheck, User } from "lucide-react";
import { useAuth } from "../auth/AuthContext";
import { validateRegistrationInputs } from "../auth/authClient";
import "./LoginView.css";

type AuthMode = "signin" | "register" | "owner";

export default function LoginView() {
  const {
    status,
    authConfigured,
    registrationEnabled,
    authError,
    networkError,
    loginWithCredentials,
    registerAccount,
    clearAuthError,
  } = useAuth();

  const [mode, setMode] = useState<AuthMode>("signin");
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);

  function switchMode(nextMode: AuthMode) {
    setMode(nextMode);
    setLocalError(null);
    setPassword("");
    setConfirmPassword("");
    clearAuthError();
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isSubmitting) return;

    setLocalError(null);
    clearAuthError();

    if (mode === "owner") {
      if (!password) {
        setLocalError("Please enter the owner password.");
        return;
      }
      setIsSubmitting(true);
      try {
        const ok = await loginWithCredentials({ password });
        if (ok) setPassword("");
      } finally {
        setIsSubmitting(false);
      }
      return;
    }

    if (mode === "register") {
      const validationErr = validateRegistrationInputs({
        email,
        password,
        confirmPassword,
      });
      if (validationErr) {
        setLocalError(validationErr);
        return;
      }
      setIsSubmitting(true);
      try {
        const ok = await registerAccount({
          email: email.trim(),
          password,
          display_name: displayName.trim() || undefined,
        });
        if (ok) {
          setPassword("");
          setConfirmPassword("");
        }
      } finally {
        setIsSubmitting(false);
      }
      return;
    }

    // Standard email + password sign-in
    const trimmedEmail = email.trim();
    if (!trimmedEmail || !trimmedEmail.includes("@")) {
      setLocalError("Please enter your account email address.");
      return;
    }
    if (!password) {
      setLocalError("Please enter your password.");
      return;
    }

    setIsSubmitting(true);
    try {
      const ok = await loginWithCredentials({
        email: trimmedEmail,
        password,
      });
      if (ok) setPassword("");
    } finally {
      setIsSubmitting(false);
    }
  }

  const displayedError = localError || authError || networkError;

  return (
    <main className="login-page">
      <section className="login-card" aria-labelledby="login-heading">
        <div className="login-brand">
          <div className="login-brand-mark" aria-hidden="true">
            <ShieldCheck size={22} />
          </div>
          <div>
            <h1 id="login-heading" className="login-title">
              DOIT AI
            </h1>
            <p className="login-subtitle">Personal Execution Assistant</p>
          </div>
        </div>

        <p className="login-description">
          {mode === "register"
            ? "Create your private DOIT AI workspace account."
            : mode === "owner"
            ? "Sign in with your workspace owner password."
            : "Sign in to access your private workspace, missions, and memory."}
        </p>

        {registrationEnabled && mode !== "owner" && (
          <div className="login-tabs" role="tablist" aria-label="Authentication mode">
            <button
              type="button"
              role="tab"
              aria-selected={mode === "signin"}
              className={`login-tab ${mode === "signin" ? "login-tab-active" : ""}`}
              onClick={() => switchMode("signin")}
              disabled={isSubmitting}
            >
              Sign in
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "register"}
              className={`login-tab ${mode === "register" ? "login-tab-active" : ""}`}
              onClick={() => switchMode("register")}
              disabled={isSubmitting}
            >
              Create account
            </button>
          </div>
        )}

        {!authConfigured && (
          <div className="login-alert login-alert-warning" role="alert">
            Authentication is not configured on the server. Set{" "}
            <code>DOIT_OWNER_PASSWORD_HASH</code> and{" "}
            <code>DOIT_SESSION_SECRET</code> before signing in.
          </div>
        )}

        {status === "session_expired" && !displayedError && (
          <div className="login-alert login-alert-warning" role="status">
            Your session has expired. Please sign in again.
          </div>
        )}

        {displayedError && (
          <div className="login-alert login-alert-error" role="alert">
            {displayedError}
          </div>
        )}

        <form className="login-form" onSubmit={handleSubmit}>
          {mode === "register" && (
            <>
              <label htmlFor="auth-display-name" className="login-label">
                Display Name <span className="login-optional">(optional)</span>
              </label>
              <div className="login-input-wrap">
                <User size={16} className="login-input-icon" aria-hidden="true" />
                <input
                  id="auth-display-name"
                  name="display_name"
                  type="text"
                  autoComplete="name"
                  className="login-input"
                  placeholder="Your name"
                  maxLength={100}
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  disabled={isSubmitting}
                />
              </div>
            </>
          )}

          {mode !== "owner" && (
            <>
              <label htmlFor="auth-email" className="login-label">
                Email Address
              </label>
              <div className="login-input-wrap">
                <Mail size={16} className="login-input-icon" aria-hidden="true" />
                <input
                  id="auth-email"
                  name="email"
                  type="email"
                  autoComplete="email"
                  className="login-input"
                  placeholder="you@example.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  disabled={isSubmitting}
                  autoFocus
                />
              </div>
            </>
          )}

          <label htmlFor="auth-password" className="login-label">
            {mode === "owner" ? "Owner Password" : "Password"}
          </label>
          <div className="login-input-wrap">
            <Lock size={16} className="login-input-icon" aria-hidden="true" />
            <input
              id="auth-password"
              name="password"
              type={showPassword ? "text" : "password"}
              autoComplete={
                mode === "register" ? "new-password" : "current-password"
              }
              className="login-input"
              placeholder={
                mode === "register"
                  ? "Minimum 10 characters"
                  : mode === "owner"
                  ? "Enter owner password"
                  : "Enter your password"
              }
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              disabled={isSubmitting}
              autoFocus={mode === "owner"}
            />
            <button
              type="button"
              className="login-toggle-btn"
              onClick={() => setShowPassword((prev) => !prev)}
              aria-label={showPassword ? "Hide password" : "Show password"}
              title={showPassword ? "Hide password" : "Show password"}
            >
              {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
            </button>
          </div>

          {mode === "register" && (
            <>
              <label htmlFor="auth-confirm-password" className="login-label">
                Confirm Password
              </label>
              <div className="login-input-wrap">
                <Lock size={16} className="login-input-icon" aria-hidden="true" />
                <input
                  id="auth-confirm-password"
                  name="confirm_password"
                  type={showPassword ? "text" : "password"}
                  autoComplete="new-password"
                  className="login-input"
                  placeholder="Re-enter your password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  disabled={isSubmitting}
                />
              </div>
            </>
          )}

          <button
            type="submit"
            className="login-submit-btn"
            disabled={isSubmitting || !authConfigured}
          >
            {isSubmitting
              ? mode === "register"
                ? "Creating account..."
                : "Signing in..."
              : mode === "register"
              ? "Create account"
              : "Sign in"}
          </button>
        </form>

        <div className="login-footer-links">
          {mode === "owner" ? (
            <button
              type="button"
              className="login-link-btn"
              onClick={() => switchMode("signin")}
              disabled={isSubmitting}
            >
              Sign in with email instead
            </button>
          ) : (
            <button
              type="button"
              className="login-link-btn"
              onClick={() => switchMode("owner")}
              disabled={isSubmitting}
            >
              Workspace owner password sign-in
            </button>
          )}
          {!registrationEnabled && mode === "signin" && (
            <span className="login-signup-note">
              Public registration is currently disabled.
            </span>
          )}
        </div>
      </section>
    </main>
  );
}
