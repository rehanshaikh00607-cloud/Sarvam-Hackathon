import { Moon, Sun } from "lucide-react";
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
  return (
    <section className="workspace-section" aria-label="Settings">
      <div className="workspace-section-header">
        <div>
          <h1 className="workspace-page-title">Settings & Memory</h1>
          <p className="workspace-page-subtitle">
            Manage workspace appearance, connection diagnostics, and persistent personal agent memory.
          </p>
        </div>
      </div>

      <div className="settings-grid">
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
