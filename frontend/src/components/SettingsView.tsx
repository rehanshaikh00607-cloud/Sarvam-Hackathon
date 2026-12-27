import { FormEvent, useState } from "react";
import { KeyRound, LogOut, Moon, Shield, Sun, UserCheck } from "lucide-react";
import { useAuth } from "../auth/AuthContext";
import MemorySection from "./MemorySection";
import type { ThemeMode } from "./Sidebar";

interface SettingsViewProps {
  theme: ThemeMode;
  onSetTheme: (theme: ThemeMode) => void;
  connectionStatus: "checking" | "connected" | "disconnected";
  backendApp: string | null;
}

export default function SettingsView({
  theme,
  onSetTheme,
  connectionStatus,
  backendApp,
}: SettingsViewProps) {
  const { user, changePassword, logout, logoutAll } = useAuth();
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [pwSaving, setPwSaving] = useState(false);
  const [pwError, setPwError] = useState<string | null>(null);
  const [pwSuccess, setPwSuccess] = useState<string | null>(null);
  const [loggingOut, setLoggingOut] = useState(false);
  const [loggingOutAll, setLoggingOutAll] = useState(false);
  const [logoutError, setLogoutError] = useState<string | null>(null);

  async function handlePasswordSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pwSaving) return;

    setPwError(null);
    setPwSuccess(null);

    if (!currentPassword) {
      setPwError("Please enter your current password.");
      return;
    }
    if (newPassword.length < 10) {
      setPwError("New password must be at least 10 characters long.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setPwError("New passwords do not match.");
      return;
    }

    setPwSaving(true);
    try {
      const res = await changePassword({
        current_password: currentPassword,
        new_password: newPassword,
      });
      if (!res.ok) {
        setPwError(res.error ?? "Unable to update password.");
        return;
      }
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setPwSuccess("Password updated. All other active sessions have been signed out.");
    } finally {
      setPwSaving(false);
    }
  }

  async function handleLogoutCurrent() {
    if (loggingOut || loggingOutAll) return;
    setLogoutError(null);
    setLoggingOut(true);
    try {
      const res = await logout();
      if (!res.ok) {
        setLogoutError(res.error ?? "Unable to sign out.");
      }
    } finally {
      setLoggingOut(false);
    }
  }

  async function handleLogoutAll() {
    if (loggingOut || loggingOutAll) return;
    setLogoutError(null);
    setLoggingOutAll(true);
    try {
      const res = await logoutAll();
      if (!res.ok) {
        setLogoutError(res.error ?? "Unable to sign out all devices.");
      }
    } finally {
      setLoggingOutAll(false);
    }
  }

  return (
    <section className="workspace-section" aria-label="Settings">
      <div className="workspace-section-header">
        <div>
          <h1 className="workspace-page-title">Settings &amp; Memory</h1>
          <p className="workspace-page-subtitle">
            Manage your account, security, workspace appearance, and persistent personal agent memory.
          </p>
        </div>
      </div>

      <div className="settings-grid">
        <div className="settings-card">
          <h2 className="settings-card-title">
            <UserCheck size={16} style={{ marginRight: 6, verticalAlign: "text-bottom" }} />
            Account &amp; Sessions
          </h2>
          <p className="settings-card-desc">
            Signed in as{" "}
            <strong>{user?.display_name ?? "Account"}</strong>
            {user?.email ? ` (${user.email})` : ""} — role:{" "}
            <code>{user?.role ?? "user"}</code>.
          </p>
          {logoutError && (
            <div className="login-alert login-alert-error" role="alert" style={{ marginTop: 10 }}>
              {logoutError}
            </div>
          )}
          <div style={{ marginTop: 12, display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button
              type="button"
              className="delete-confirm-cancel btn-with-icon"
              onClick={handleLogoutCurrent}
              disabled={loggingOut || loggingOutAll}
            >
              <LogOut size={15} />
              {loggingOut ? "Signing out..." : "Sign out"}
            </button>
            <button
              type="button"
              className="delete-confirm-cancel btn-with-icon"
              onClick={handleLogoutAll}
              disabled={loggingOut || loggingOutAll}
            >
              <LogOut size={15} />
              {loggingOutAll ? "Signing out all devices..." : "Sign out all devices"}
            </button>
          </div>
        </div>

        <div className="settings-card">
          <h2 className="settings-card-title">
            <KeyRound size={16} style={{ marginRight: 6, verticalAlign: "text-bottom" }} />
            Change Password
          </h2>
          {user?.id === null ? (
            <p className="settings-card-desc">
              <Shield size={14} style={{ marginRight: 4, verticalAlign: "text-bottom" }} />
              Legacy environment-configured owner sessions cannot change password here.
            </p>
          ) : (
            <form onSubmit={handlePasswordSubmit} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
              {pwError && (
                <div className="login-alert login-alert-error" role="alert" style={{ marginBottom: 4 }}>
                  {pwError}
                </div>
              )}
              {pwSuccess && (
                <div className="login-alert login-alert-warning" role="status" style={{ marginBottom: 4 }}>
                  {pwSuccess}
                </div>
              )}
              <input
                type="password"
                className="text-input"
                placeholder="Current password"
                autoComplete="current-password"
                value={currentPassword}
                onChange={(e) => setCurrentPassword(e.target.value)}
                disabled={pwSaving}
              />
              <input
                type="password"
                className="text-input"
                placeholder="New password (min 10 chars)"
                autoComplete="new-password"
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                disabled={pwSaving}
              />
              <input
                type="password"
                className="text-input"
                placeholder="Confirm new password"
                autoComplete="new-password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                disabled={pwSaving}
              />
              <button type="submit" className="save-button" disabled={pwSaving}>
                {pwSaving ? "Updating..." : "Update password"}
              </button>
            </form>
          )}
        </div>

        <div className="settings-card">
          <h2 className="settings-card-title">Appearance</h2>
          <p className="settings-card-desc">
            Choose between Light and Dark mode for your DOIT AI workspace.
          </p>
          <div className="settings-theme-options">
            <button
              type="button"
              className={`filter-button btn-with-icon ${
                theme === "light" ? "filter-active" : ""
              }`}
              onClick={() => onSetTheme("light")}
            >
              <Sun size={15} />
              Light
            </button>
            <button
              type="button"
              className={`filter-button btn-with-icon ${
                theme === "dark" ? "filter-active" : ""
              }`}
              onClick={() => onSetTheme("dark")}
            >
              <Moon size={15} />
              Dark
            </button>
          </div>
        </div>

        <div className="settings-card">
          <h2 className="settings-card-title">Backend Connection</h2>
          <p className="settings-card-desc">
            Live FastAPI + Sarvam 105B / Saaras v4 / Bulbul v4 Flash service status.
          </p>
          <div className={`status-badge status-${connectionStatus}`}>
            <span className="status-dot" aria-hidden="true" />
            <span>
              {connectionStatus === "checking" && "Checking backend..."}
              {connectionStatus === "connected" &&
                `${backendApp ?? "DOIT AI"} connected`}
              {connectionStatus === "disconnected" && "Backend disconnected"}
            </span>
          </div>
        </div>
      </div>

      <MemorySection />
    </section>
  );
}
