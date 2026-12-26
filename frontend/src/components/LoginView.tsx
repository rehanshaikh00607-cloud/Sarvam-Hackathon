import { FormEvent, useState } from "react";
import { Eye, EyeOff, Lock, ShieldCheck } from "lucide-react";
import "./LoginView.css";

interface LoginViewProps {
  authConfigured: boolean;
  onLoginSuccess: () => void;
}

export default function LoginView({
  authConfigured,
  onLoginSuccess,
}: LoginViewProps) {
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isSubmitting) return;

    if (!password) {
      setErrorMessage("Please enter the owner password.");
      return;
    }

    setIsSubmitting(true);
    setErrorMessage(null);

    try {
      const response = await fetch("/api/auth/login", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ password }),
      });

      if (!response.ok) {
        const body = await response.json().catch(() => null);
        const detail =
          body && typeof body.detail === "string"
            ? body.detail
            : response.status === 401
            ? "Invalid password."
            : "Unable to sign in.";
        setErrorMessage(detail);
        return;
      }

      setPassword("");
      onLoginSuccess();
    } catch {
      setErrorMessage("Unable to reach the DOIT AI backend.");
    } finally {
      setIsSubmitting(false);
    }
  }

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
          Sign in with your owner password to access your workspace, missions,
          and execution engine.
        </p>

        {!authConfigured && (
          <div className="login-alert login-alert-warning" role="alert">
            Owner authentication is not configured on the server. Set{" "}
            <code>DOIT_OWNER_PASSWORD_HASH</code> and{" "}
            <code>DOIT_SESSION_SECRET</code> in your environment before signing
            in.
          </div>
        )}

        {errorMessage && (
          <div className="login-alert login-alert-error" role="alert">
            {errorMessage}
          </div>
        )}

        <form className="login-form" onSubmit={handleSubmit}>
          <label htmlFor="owner-password" className="login-label">
            Owner Password
          </label>
          <div className="login-input-wrap">
            <Lock size={16} className="login-input-icon" aria-hidden="true" />
            <input
              id="owner-password"
              name="password"
              type={showPassword ? "text" : "password"}
              autoComplete="current-password"
              className="login-input"
              placeholder="Enter owner password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              disabled={isSubmitting}
              autoFocus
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

          <button
            type="submit"
            className="login-submit-btn"
            disabled={isSubmitting || !password}
          >
            {isSubmitting ? "Signing in..." : "Sign In"}
          </button>
        </form>
      </section>
    </main>
  );
}
