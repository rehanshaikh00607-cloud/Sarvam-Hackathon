import {
  Activity,
  Calendar,
  CheckSquare,
  FileText,
  History,
  LogOut,
  Mail,
  MessageSquarePlus,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Rocket,
  Search,
  Settings,
  Sparkles,
  Sun,
  Sunrise,
  Target,
  User,
  Bell,
  X,
} from "lucide-react";
import type { AuthUser } from "../auth/authClient";
import "./Sidebar.css";

export type NavViewId =
  | "home"
  | "my-day"
  | "missions"
  | "tasks"
  | "documents"
  | "email"
  | "research"
  | "calendar"
  | "reminders"
  | "goals"
  | "executions"
  | "history"
  | "settings";

export type ThemeMode = "light" | "dark";

interface NavItem {
  id: NavViewId;
  label: string;
  icon: typeof MessageSquarePlus;
}

const MAIN_ITEMS: NavItem[] = [
  { id: "home", label: "New Chat", icon: MessageSquarePlus },
  { id: "my-day", label: "My Day", icon: Sunrise },
  { id: "missions", label: "Mission Mode", icon: Rocket },
];

const WORKSPACE_ITEMS: NavItem[] = [
  { id: "tasks", label: "Tasks", icon: CheckSquare },
  { id: "documents", label: "Documents", icon: FileText },
  { id: "email", label: "Email", icon: Mail },
  { id: "research", label: "Research", icon: Search },
  { id: "calendar", label: "Calendar", icon: Calendar },
  { id: "reminders", label: "Reminders", icon: Bell },
  { id: "goals", label: "Goals", icon: Target },
];

const ACTIVITY_ITEMS: NavItem[] = [
  { id: "executions", label: "Recent Executions", icon: Activity },
  { id: "history", label: "Activity History", icon: History },
];

interface SidebarProps {
  activeView: NavViewId;
  onSelectView: (view: NavViewId) => void;
  onNewChat: () => void;
  collapsed: boolean;
  onToggleCollapse: () => void;
  theme: ThemeMode;
  onToggleTheme: () => void;
  mobileOpen: boolean;
  onCloseMobile: () => void;
  connectionStatus: "checking" | "connected" | "disconnected";
  user: AuthUser | null;
  onLogout: () => void;
}

export default function Sidebar({
  activeView,
  onSelectView,
  onNewChat,
  collapsed,
  onToggleCollapse,
  theme,
  onToggleTheme,
  mobileOpen,
  onCloseMobile,
  connectionStatus,
  user,
  onLogout,
}: SidebarProps) {
  function handleNavClick(id: NavViewId) {
    if (id === "home") {
      onNewChat();
    } else {
      onSelectView(id);
    }
    onCloseMobile();
  }

  function renderNavGroup(title: string, items: NavItem[]) {
    return (
      <div className="sidebar-group">
        {!collapsed && <div className="sidebar-group-label">{title}</div>}
        <ul className="sidebar-nav-list">
          {items.map((item) => {
            const Icon = item.icon;
            const isActive = activeView === item.id;
            return (
              <li key={item.id}>
                <button
                  type="button"
                  className={`sidebar-nav-item ${isActive ? "is-active" : ""}`}
                  onClick={() => handleNavClick(item.id)}
                  title={collapsed ? item.label : undefined}
                  data-tooltip={collapsed ? item.label : undefined}
                  aria-current={isActive ? "page" : undefined}
                >
                  <Icon size={18} strokeWidth={1.85} className="sidebar-icon" />
                  {!collapsed && (
                    <span className="sidebar-label">{item.label}</span>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      </div>
    );
  }

  return (
    <>
      {mobileOpen && (
        <div
          className="sidebar-backdrop"
          onClick={onCloseMobile}
          aria-hidden="true"
        />
      )}

      <aside
        className={`app-sidebar ${collapsed ? "is-collapsed" : ""} ${
          mobileOpen ? "is-mobile-open" : ""
        }`}
        aria-label="Primary navigation"
      >
        <div className="sidebar-brand">
          <button
            type="button"
            className="sidebar-brand-button"
            onClick={() => handleNavClick("home")}
            title="DOIT AI — New Chat"
          >
            <span className="sidebar-logo-mark" aria-hidden="true">
              <Sparkles size={18} strokeWidth={2.1} />
            </span>
            {!collapsed && (
              <span className="sidebar-brand-text">
                <span className="sidebar-brand-name">DOIT AI</span>
                <span className="sidebar-brand-sub">Personal Assistant</span>
              </span>
            )}
          </button>

          <button
            type="button"
            className="sidebar-mobile-close"
            onClick={onCloseMobile}
            aria-label="Close navigation menu"
          >
            <X size={18} />
          </button>
        </div>

        <nav className="sidebar-scroll">
          {renderNavGroup("MAIN", MAIN_ITEMS)}
          {renderNavGroup("WORKSPACE", WORKSPACE_ITEMS)}
          {renderNavGroup("ACTIVITY", ACTIVITY_ITEMS)}
        </nav>

        <div className="sidebar-footer">
          <div
            className={`sidebar-connection status-${connectionStatus}`}
            title={
              connectionStatus === "connected"
                ? "Backend connected"
                : connectionStatus === "checking"
                ? "Checking backend..."
                : "Backend disconnected"
            }
          >
            <span className="status-dot" aria-hidden="true" />
            {!collapsed && (
              <span className="sidebar-connection-text">
                {connectionStatus === "connected"
                  ? "Sarvam Connected"
                  : connectionStatus === "checking"
                  ? "Connecting..."
                  : "Offline"}
              </span>
            )}
          </div>

          {user && !collapsed && (
            <div
              className="sidebar-status-row"
              style={{ marginBottom: 4 }}
              title={user.email ?? user.display_name}
            >
              <User size={15} strokeWidth={1.85} className="sidebar-icon" />
              <span
                className="sidebar-status-text"
                style={{
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
              >
                {user.display_name}
              </span>
            </div>
          )}

          <button
            type="button"
            className={`sidebar-nav-item ${
              activeView === "settings" ? "is-active" : ""
            }`}
            onClick={() => handleNavClick("settings")}
            title={collapsed ? "Settings" : undefined}
            data-tooltip={collapsed ? "Settings" : undefined}
            aria-current={activeView === "settings" ? "page" : undefined}
          >
            <Settings size={18} strokeWidth={1.85} className="sidebar-icon" />
            {!collapsed && <span className="sidebar-label">Settings</span>}
          </button>

          <button
            type="button"
            className="sidebar-nav-item"
            onClick={onToggleTheme}
            title={
              collapsed
                ? theme === "dark"
                  ? "Switch to Light mode"
                  : "Switch to Dark mode"
                : undefined
            }
            data-tooltip={
              collapsed
                ? theme === "dark"
                  ? "Light mode"
                  : "Dark mode"
                : undefined
            }
          >
            {theme === "dark" ? (
              <Sun size={18} strokeWidth={1.85} className="sidebar-icon" />
            ) : (
              <Moon size={18} strokeWidth={1.85} className="sidebar-icon" />
            )}
            {!collapsed && (
              <span className="sidebar-label">
                {theme === "dark" ? "Light Mode" : "Dark Mode"}
              </span>
            )}
          </button>

          <button
            type="button"
            className="sidebar-nav-item"
            onClick={onLogout}
            title={collapsed ? "Log out" : undefined}
            data-tooltip={collapsed ? "Log out" : undefined}
          >
            <LogOut size={18} strokeWidth={1.85} className="sidebar-icon" />
            {!collapsed && <span className="sidebar-label">Log out</span>}
          </button>

          <button
            type="button"
            className="sidebar-nav-item sidebar-collapse-btn"
            onClick={onToggleCollapse}
            title={collapsed ? "Expand sidebar" : "Collapse sidebar"}
            data-tooltip={collapsed ? "Expand" : undefined}
            aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          >
            {collapsed ? (
              <PanelLeftOpen
                size={18}
                strokeWidth={1.85}
                className="sidebar-icon"
              />
            ) : (
              <PanelLeftClose
                size={18}
                strokeWidth={1.85}
                className="sidebar-icon"
              />
            )}
            {!collapsed && <span className="sidebar-label">Collapse</span>}
          </button>
        </div>
      </aside>
    </>
  );
}
