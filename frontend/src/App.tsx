import { FormEvent, useEffect, useRef, useState } from "react";
import {
  Bell,
  Calendar,
  CheckSquare,
  FileText,
  Menu,
  Search,
} from "lucide-react";
import Sidebar, { NavViewId, ThemeMode } from "./components/Sidebar";
import LoginView from "./components/LoginView";
import { useAuth } from "./auth/AuthContext";
import { isStaleAuthEpoch } from "./auth/authClient";
import {
  ActivityHistoryView,
  RecentExecutionsView,
} from "./components/ActivityViews";
import SettingsView from "./components/SettingsView";
import ExecutionSection from "./components/ExecutionSection";
import MissionSection from "./components/MissionSection";
import GoalsSection from "./components/GoalsSection";
import ProactiveSection from "./components/ProactiveSection";
import RemindersSection from "./components/RemindersSection";
import DocumentsSection from "./components/DocumentsSection";
import EmailSection from "./components/EmailSection";
import ResearchSection from "./components/ResearchSection";
import CalendarSection from "./components/CalendarSection";

type ConnectionStatus = "checking" | "connected" | "disconnected";

type ToolName =
  | "tasks"
  | "documents"
  | "email"
  | "research"
  | "calendar"
  | "none";

const TOOL_VIEW_MAP: Partial<
  Record<ToolName, { view: NavViewId; label: string }>
> = {
  documents: { view: "documents", label: "Open Documents" },
  email: { view: "email", label: "Open Email Drafts" },
  research: { view: "research", label: "Open Research" },
  calendar: { view: "calendar", label: "Open Calendar" },
};

function getTimeGreeting(): string {
  const hour = new Date().getHours();
  if (hour < 12) return "Good morning!";
  if (hour < 17) return "Good afternoon!";
  return "Good evening!";
}

type TaskPriority = "low" | "normal" | "high";
type TaskFilter = "all" | "pending" | "completed";

interface HealthResponse {
  status: string;
  app: string;
}

interface PlanStep {
  title: string;
  description: string;
  tool: ToolName;
  requires_approval: boolean;
}

interface PlanResponse {
  summary: string;
  steps: PlanStep[];
}

interface TaskDraft {
  title: string;
  description: string;
  deadline: string;
  priority: TaskPriority;
}

interface SavedTask {
  id: number;
  title: string;
  description: string | null;
  deadline: string | null;
  priority: TaskPriority;
  status: "pending" | "completed";
  created_at: string;
  updated_at: string;
}

interface ExecuteTaskResponse {
  status: "executed";
  tool: "tasks";
  task: SavedTask;
}

interface StepExecutionState {
  isExecuting: boolean;
  error: string | null;
  receipt: SavedTask | null;
}

function buildInitialDrafts(steps: PlanStep[]): Record<number, TaskDraft> {
  const drafts: Record<number, TaskDraft> = {};
  steps.forEach((step, index) => {
    if (step.tool === "tasks") {
      drafts[index] = {
        title: step.title,
        description: step.description,
        deadline: "",
        priority: "normal",
      };
    }
  });
  return drafts;
}

function extractApiError(errorBody: unknown, fallback: string): string {
  if (!errorBody || typeof errorBody !== "object") return fallback;
  const detail = (errorBody as { detail?: unknown }).detail;
  if (typeof detail === "string" && detail) return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as { msg?: unknown };
    if (typeof first?.msg === "string" && first.msg) return first.msg;
  }
  return fallback;
}

const VIEW_PATHS: Record<NavViewId, string> = {
  home: "/",
  "my-day": "/my-day",
  missions: "/missions",
  tasks: "/tasks",
  documents: "/documents",
  email: "/email",
  research: "/research",
  calendar: "/calendar",
  reminders: "/reminders",
  goals: "/goals",
  executions: "/executions",
  history: "/history",
  settings: "/settings",
};

const VIEW_TITLES: Record<NavViewId, string> = {
  home: "DOIT AI — AI Chat",
  "my-day": "DOIT AI — My Day",
  missions: "DOIT AI — Mission Mode",
  tasks: "DOIT AI — Tasks",
  documents: "DOIT AI — Documents",
  email: "DOIT AI — Email",
  research: "DOIT AI — Research",
  calendar: "DOIT AI — Calendar",
  reminders: "DOIT AI — Reminders",
  goals: "DOIT AI — Goals",
  executions: "DOIT AI — Recent Executions",
  history: "DOIT AI — Activity History",
  settings: "DOIT AI — Settings",
};

function viewFromPathname(pathname: string): NavViewId {
  const normalized = pathname.replace(/\/+$/, "") || "/";
  for (const [view, path] of Object.entries(VIEW_PATHS) as Array<
    [NavViewId, string]
  >) {
    if (path === normalized) return view;
  }
  return "home";
}

function prefersReducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches
  );
}

export default function App() {
  const [activeView, setActiveView] = useState<NavViewId>(() =>
    typeof window !== "undefined"
      ? viewFromPathname(window.location.pathname)
      : "home"
  );
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const mobileMenuBtnRef = useRef<HTMLButtonElement | null>(null);
  const [theme, setTheme] = useState<ThemeMode>(() => {
    try {
      return localStorage.getItem("doit-theme") === "dark" ? "dark" : "light";
    } catch {
      return "light";
    }
  });
  const [selectedWorkflowId, setSelectedWorkflowId] = useState<number | null>(
    null
  );
  const [chatResetKey, setChatResetKey] = useState(0);

  const { status: authStatus, user, logout, notifySessionExpired } = useAuth();
  const [task, setTask] = useState("");
  const [connectionStatus, setConnectionStatus] =
    useState<ConnectionStatus>("checking");
  const [backendApp, setBackendApp] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const isSubmittingPlanRef = useRef(false);
  const authEpochRef = useRef(0);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [failedRequest, setFailedRequest] = useState<string | null>(null);
  const [plan, setPlan] = useState<PlanResponse | null>(null);
  const [lastRequest, setLastRequest] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<number, TaskDraft>>({});
  const [executionStates, setExecutionStates] = useState<
    Record<number, StepExecutionState>
  >({});
  const [savedTasks, setSavedTasks] = useState<SavedTask[]>([]);
  const [tasksLoading, setTasksLoading] = useState(true);
  const [tasksError, setTasksError] = useState<string | null>(null);
  const [taskFilter, setTaskFilter] = useState<TaskFilter>("all");
  const [confirmDeleteId, setConfirmDeleteId] = useState<number | null>(null);
  const [editingTaskId, setEditingTaskId] = useState<number | null>(null);
  const [editDraft, setEditDraft] = useState<TaskDraft | null>(null);
  const [editError, setEditError] = useState<string | null>(null);
  const [taskActionPending, setTaskActionPending] = useState<
    Record<number, "completing" | "deleting" | "saving">
  >({});
  const [workspaceHasActivity, setWorkspaceHasActivity] = useState(true);
  const [onboardingDismissed, setOnboardingDismissed] = useState(false);

  const onboardingStorageKey =
    user?.id != null
      ? `doit_onboarding_dismissed_${user.id}`
      : "doit_onboarding_dismissed_owner";

  useEffect(() => {
    try {
      setOnboardingDismissed(localStorage.getItem(onboardingStorageKey) === "1");
    } catch {
      setOnboardingDismissed(false);
    }
  }, [onboardingStorageKey]);

  const dismissOnboarding = () => {
    setOnboardingDismissed(true);
    try {
      localStorage.setItem(onboardingStorageKey, "1");
    } catch {
      // Ignore storage errors in restricted contexts.
    }
  };

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem("doit-theme", theme);
    } catch {
      // Ignore storage errors in restricted contexts.
    }
  }, [theme]);

  useEffect(() => {
    if (
      authStatus !== "authenticated" ||
      tasksLoading ||
      savedTasks.length > 0 ||
      onboardingDismissed ||
      activeView !== "home"
    ) {
      return;
    }
    let cancelled = false;
    async function checkEmptyWorkspace() {
      try {
        const endpoints = [
          "/api/workflows?limit=1",
          "/api/missions",
          "/api/documents",
          "/api/research",
        ];
        const results = await Promise.all(
          endpoints.map((ep) =>
            fetch(ep, { credentials: "same-origin" })
              .then((r) => (r.ok ? r.json() : []))
              .catch(() => [])
          )
        );
        if (cancelled) return;
        const hasAny = results.some(
          (data) => Array.isArray(data) && data.length > 0
        );
        setWorkspaceHasActivity(hasAny);
      } catch {
        if (!cancelled) {
          setWorkspaceHasActivity(true);
        }
      }
    }
    checkEmptyWorkspace();
    return () => {
      cancelled = true;
    };
  }, [authStatus, tasksLoading, savedTasks.length, onboardingDismissed, activeView, user?.id]);

  useEffect(() => {
    let isMounted = true;

    async function checkBackendHealth() {
      try {
        const response = await fetch("/health");
        if (!response.ok) {
          throw new Error(`HTTP ${response.status}`);
        }
        const data: HealthResponse = await response.json();
        if (isMounted && data.status === "ok") {
          setConnectionStatus("connected");
          setBackendApp(data.app);
        } else if (isMounted) {
          setConnectionStatus("disconnected");
        }
      } catch {
        if (isMounted) {
          setConnectionStatus("disconnected");
        }
      }
    }

    checkBackendHealth();
    return () => {
      isMounted = false;
    };
  }, []);

  useEffect(() => {
    authEpochRef.current += 1;
    if (authStatus !== "authenticated") {
      setSavedTasks([]);
      setWorkspaceHasActivity(true);
      setPlan(null);
      setLastRequest(null);
      setDrafts({});
      setExecutionStates({});
      setSelectedWorkflowId(null);
      setErrorMessage(null);
      setFailedRequest(null);
      return;
    }
    let isMounted = true;

    async function loadSavedTasks() {
      setTasksLoading(true);
      try {
        const response = await fetch("/api/tasks", {
          credentials: "same-origin",
        });
        if (response.status === 401) {
          if (isMounted) notifySessionExpired();
          return;
        }
        if (!response.ok) {
          throw new Error(`HTTP ${response.status}`);
        }
        const data: SavedTask[] = await response.json();
        if (isMounted) {
          setSavedTasks(data);
          setTasksError(null);
        }
      } catch (error) {
        if (isMounted) {
          const message =
            error instanceof Error && error.message
              ? error.message
              : "Unable to load saved tasks.";
          setTasksError(message);
        }
      } finally {
        if (isMounted) {
          setTasksLoading(false);
        }
      }
    }

    loadSavedTasks();
    return () => {
      isMounted = false;
    };
  }, [authStatus, user?.id, notifySessionExpired]);

  async function handleLogout() {
    await logout();
  }

  async function submitPlanRequest(requestText: string) {
    if (isSubmittingPlanRef.current || isLoading) return;

    const trimmed = requestText.trim();
    if (!trimmed) {
      setErrorMessage("Please enter a request before generating a plan.");
      setFailedRequest(null);
      return;
    }

    const startedEpoch = authEpochRef.current;
    isSubmittingPlanRef.current = true;
    setIsLoading(true);
    setErrorMessage(null);
    setFailedRequest(null);

    try {
      const response = await fetch("/api/agent/plan", {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ request: trimmed }),
      });

      if (isStaleAuthEpoch(startedEpoch, authEpochRef.current)) {
        return;
      }

      if (!response.ok) {
        let detail =
          "DOIT couldn't generate your plan right now. Please try again.";
        if (response.status === 422) {
          try {
            detail = extractApiError(await response.json(), detail);
          } catch {
            // Keep safe fallback message.
          }
        } else if (response.status === 503) {
          detail =
            "Sarvam AI is not configured. Set SARVAM_API_KEY in backend .env.";
        }
        throw new Error(detail);
      }

      const data: PlanResponse = await response.json();
      if (isStaleAuthEpoch(startedEpoch, authEpochRef.current)) {
        return;
      }
      setPlan(data);
      setLastRequest(trimmed);
      setDrafts(buildInitialDrafts(data.steps));
      setExecutionStates({});
      setFailedRequest(null);
      setTask("");
    } catch (error) {
      if (isStaleAuthEpoch(startedEpoch, authEpochRef.current)) {
        return;
      }
      const message =
        error instanceof Error && error.message
          ? error.message
          : "DOIT couldn't generate your plan right now. Please try again.";
      setFailedRequest(trimmed);
      setErrorMessage(message);
    } finally {
      isSubmittingPlanRef.current = false;
      setIsLoading(false);
    }
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await submitPlanRequest(task);
  }

  function updateDraft(index: number, patch: Partial<TaskDraft>) {
    setDrafts((prev) => ({
      ...prev,
      [index]: {
        ...prev[index],
        ...patch,
      },
    }));
    setExecutionStates((prev) => {
      const current = prev[index];
      if (!current?.error) return prev;
      return {
        ...prev,
        [index]: { ...current, error: null },
      };
    });
  }

  async function handleApproveTask(index: number) {
    const currentState = executionStates[index];
    if (currentState?.isExecuting || currentState?.receipt) return;

    const draft = drafts[index];
    if (!draft) return;

    const trimmedTitle = draft.title.trim();
    if (!trimmedTitle) {
      setExecutionStates((prev) => ({
        ...prev,
        [index]: {
          isExecuting: false,
          error: "Task title is required before creating a task.",
          receipt: null,
        },
      }));
      return;
    }

    setExecutionStates((prev) => ({
      ...prev,
      [index]: { isExecuting: true, error: null, receipt: null },
    }));

    try {
      const response = await fetch("/api/agent/execute", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          tool: "tasks",
          approved: true,
          title: trimmedTitle,
          description: draft.description.trim() || null,
          deadline: draft.deadline.trim() || null,
          priority: draft.priority,
        }),
      });

      if (!response.ok) {
        let detail = `Execution failed (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback HTTP status message if error body is not JSON.
        }
        throw new Error(detail);
      }

      const data: ExecuteTaskResponse = await response.json();
      setExecutionStates((prev) => ({
        ...prev,
        [index]: {
          isExecuting: false,
          error: null,
          receipt: data.task,
        },
      }));
      setSavedTasks((prev) => [
        data.task,
        ...prev.filter((item) => item.id !== data.task.id),
      ]);
      setTasksError(null);
    } catch (error) {
      const message =
        error instanceof Error && error.message
          ? error.message
          : "Unable to create task. Please check the fields and try again.";
      setExecutionStates((prev) => ({
        ...prev,
        [index]: {
          isExecuting: false,
          error: message,
          receipt: null,
        },
      }));
    }
  }

  async function handleCompleteTask(taskId: number) {
    if (taskActionPending[taskId]) return;

    setTaskActionPending((prev) => ({ ...prev, [taskId]: "completing" }));
    setTasksError(null);

    try {
      const response = await fetch(`/api/tasks/${taskId}/complete`, {
        method: "PATCH",
      });

      if (!response.ok) {
        let detail = `Failed to complete task (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback HTTP status message.
        }
        throw new Error(detail);
      }

      const updated: SavedTask = await response.json();
      setSavedTasks((prev) =>
        prev.map((item) => (item.id === updated.id ? updated : item))
      );
      setExecutionStates((prev) => {
        const next = { ...prev };
        for (const [key, value] of Object.entries(next)) {
          if (value.receipt?.id === updated.id) {
            next[Number(key)] = { ...value, receipt: updated };
          }
        }
        return next;
      });
    } catch (error) {
      const message =
        error instanceof Error && error.message
          ? error.message
          : "Unable to mark task as completed.";
      setTasksError(message);
    } finally {
      setTaskActionPending((prev) => {
        const next = { ...prev };
        delete next[taskId];
        return next;
      });
    }
  }

  async function handleDeleteTask(taskId: number) {
    if (taskActionPending[taskId]) return;

    setTaskActionPending((prev) => ({ ...prev, [taskId]: "deleting" }));
    setTasksError(null);

    try {
      const response = await fetch(`/api/tasks/${taskId}`, {
        method: "DELETE",
      });

      if (!response.ok) {
        let detail = `Failed to delete task (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback HTTP status message.
        }
        throw new Error(detail);
      }

      setSavedTasks((prev) => prev.filter((item) => item.id !== taskId));
      setConfirmDeleteId((prev) => (prev === taskId ? null : prev));
      if (editingTaskId === taskId) {
        setEditingTaskId(null);
        setEditDraft(null);
        setEditError(null);
      }
    } catch (error) {
      const message =
        error instanceof Error && error.message
          ? error.message
          : "Unable to delete task.";
      setTasksError(message);
    } finally {
      setTaskActionPending((prev) => {
        const next = { ...prev };
        delete next[taskId];
        return next;
      });
    }
  }

  function startEditingTask(saved: SavedTask) {
    setConfirmDeleteId(null);
    setEditingTaskId(saved.id);
    setEditDraft({
      title: saved.title,
      description: saved.description ?? "",
      deadline: saved.deadline ?? "",
      priority: saved.priority,
    });
    setEditError(null);
  }

  function cancelEditingTask() {
    setEditingTaskId(null);
    setEditDraft(null);
    setEditError(null);
  }

  async function handleSaveEdit(saved: SavedTask) {
    if (taskActionPending[saved.id] || !editDraft) return;

    const trimmedTitle = editDraft.title.trim();
    if (!trimmedTitle) {
      setEditError("Task title cannot be empty.");
      return;
    }

    const nextDescription = editDraft.description.trim() || null;
    const nextDeadline = editDraft.deadline.trim() || null;

    const patchPayload: Partial<{
      title: string;
      description: string | null;
      deadline: string | null;
      priority: TaskPriority;
    }> = {};

    if (trimmedTitle !== saved.title) {
      patchPayload.title = trimmedTitle;
    }
    if (nextDescription !== saved.description) {
      patchPayload.description = nextDescription;
    }
    if (nextDeadline !== saved.deadline) {
      patchPayload.deadline = nextDeadline;
    }
    if (editDraft.priority !== saved.priority) {
      patchPayload.priority = editDraft.priority;
    }

    if (Object.keys(patchPayload).length === 0) {
      cancelEditingTask();
      return;
    }

    setTaskActionPending((prev) => ({ ...prev, [saved.id]: "saving" }));
    setEditError(null);

    try {
      const response = await fetch(`/api/tasks/${saved.id}`, {
        method: "PATCH",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify(patchPayload),
      });

      if (!response.ok) {
        let detail = `Failed to update task (HTTP ${response.status}).`;
        try {
          detail = extractApiError(await response.json(), detail);
        } catch {
          // Keep fallback HTTP status message.
        }
        throw new Error(detail);
      }

      const updated: SavedTask = await response.json();
      setSavedTasks((prev) =>
        prev.map((item) => (item.id === updated.id ? updated : item))
      );
      setExecutionStates((prev) => {
        const next = { ...prev };
        for (const [key, value] of Object.entries(next)) {
          if (value.receipt?.id === updated.id) {
            next[Number(key)] = { ...value, receipt: updated };
          }
        }
        return next;
      });
      cancelEditingTask();
    } catch (error) {
      const message =
        error instanceof Error && error.message
          ? error.message
          : "Unable to save task changes.";
      setEditError(message);
    } finally {
      setTaskActionPending((prev) => {
        const next = { ...prev };
        delete next[saved.id];
        return next;
      });
    }
  }

  const pendingCount = savedTasks.filter((t) => t.status === "pending").length;
  const completedCount = savedTasks.filter(
    (t) => t.status === "completed"
  ).length;
  const filteredTasks = savedTasks.filter((t) =>
    taskFilter === "all" ? true : t.status === taskFilter
  );

  useEffect(() => {
    document.title = VIEW_TITLES[activeView] ?? "DOIT AI";
  }, [activeView]);

  useEffect(() => {
    function handlePopState() {
      setActiveView(viewFromPathname(window.location.pathname));
    }
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  useEffect(() => {
    if (!mobileMenuOpen) return;
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setMobileMenuOpen(false);
        mobileMenuBtnRef.current?.focus();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [mobileMenuOpen]);

  function navigateTo(view: NavViewId) {
    setActiveView(view);
    const targetPath = VIEW_PATHS[view] ?? "/";
    if (window.location.pathname !== targetPath) {
      window.history.pushState({ view }, "", targetPath);
    }
    window.scrollTo({
      top: 0,
      behavior: prefersReducedMotion() ? "auto" : "smooth",
    });
  }

  function handleNewChat() {
    setSelectedWorkflowId(null);
    setChatResetKey((k) => k + 1);
    navigateTo("home");
  }

  const QUICK_ACTIONS: Array<{
    label: string;
    desc: string;
    view: NavViewId;
    icon: typeof CheckSquare;
  }> = [
    {
      label: "Create Task",
      desc: "Plan & track tasks",
      view: "tasks",
      icon: CheckSquare,
    },
    {
      label: "Write Document",
      desc: "Draft notes & docs",
      view: "documents",
      icon: FileText,
    },
    {
      label: "Research",
      desc: "Web search & synthesis",
      view: "research",
      icon: Search,
    },
    {
      label: "Schedule Event",
      desc: "Smart calendar slots",
      view: "calendar",
      icon: Calendar,
    },
    {
      label: "Set Reminder",
      desc: "Time-aware alerts",
      view: "reminders",
      icon: Bell,
    },
  ];

  if (authStatus === "initializing") {
    return (
      <main className="login-page" aria-busy="true">
        <div className="login-card">
          <p className="login-description">Checking session...</p>
        </div>
      </main>
    );
  }

  if (authStatus === "unauthenticated" || authStatus === "session_expired") {
    return <LoginView />;
  }

  return (
    <div className="app-shell" key={user?.id ?? "owner"}>
      <Sidebar
        activeView={activeView}
        onSelectView={navigateTo}
        onNewChat={handleNewChat}
        collapsed={sidebarCollapsed}
        onToggleCollapse={() => setSidebarCollapsed((c) => !c)}
        theme={theme}
        onToggleTheme={() =>
          setTheme((t) => (t === "dark" ? "light" : "dark"))
        }
        mobileOpen={mobileMenuOpen}
        onCloseMobile={() => setMobileMenuOpen(false)}
        connectionStatus={connectionStatus}
        user={user}
        onLogout={handleLogout}
      />

      <div className="app-content-wrap">
        <header className="mobile-topbar">
          <button
            ref={mobileMenuBtnRef}
            type="button"
            className="mobile-menu-btn"
            onClick={() => setMobileMenuOpen(true)}
            aria-label="Open navigation menu"
            aria-expanded={mobileMenuOpen}
          >
            <Menu size={20} />
          </button>
          <span className="mobile-topbar-title">DOIT AI</span>
          <span
            className={`status-badge status-${connectionStatus}`}
            role="status"
          >
            <span className="status-dot" aria-hidden="true" />
            <span>
              {connectionStatus === "connected"
                ? "Connected"
                : connectionStatus === "checking"
                ? "Checking..."
                : "Offline"}
            </span>
          </span>
        </header>

        <main className="app-main">
          <div className="workspace-container">
            {activeView === "home" && (
              <div className="home-chat-view">
                <section className="home-hero" aria-label="Welcome">
                  <h1 className="home-greeting">{getTimeGreeting()}</h1>
                  <p className="home-prompt">
                    What would you like to get done today?
                  </p>
                  <div style={{ marginTop: "12px" }}>
                    <button
                      type="button"
                      className="step-nav-button"
                      onClick={() => navigateTo("missions")}
                    >
                      Try Flagship Mission Mode →
                    </button>
                  </div>
                </section>

                <section
                  className="quick-actions-grid"
                  aria-label="Quick actions"
                >
                  {QUICK_ACTIONS.map((action) => {
                    const Icon = action.icon;
                    return (
                      <button
                        key={action.label}
                        type="button"
                        className="quick-action-card"
                        onClick={() => navigateTo(action.view)}
                      >
                        <span className="quick-action-icon" aria-hidden="true">
                          <Icon size={18} strokeWidth={1.85} />
                        </span>
                        <span className="quick-action-title">
                          {action.label}
                        </span>
                        <span className="quick-action-desc">{action.desc}</span>
                      </button>
                    );
                  })}
                </section>

                {!tasksLoading &&
                  savedTasks.length === 0 &&
                  !workspaceHasActivity &&
                  !onboardingDismissed && (
                  <section
                    className="empty-state-card"
                    aria-label="Getting started"
                    style={{ textAlign: "left", alignItems: "flex-start" }}
                  >
                    <div
                      style={{
                        width: "100%",
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: "12px",
                      }}
                    >
                      <h2 className="empty-state-title" style={{ fontSize: "1.1rem" }}>
                        Welcome to DOIT AI
                      </h2>
                      <button
                        type="button"
                        className="delete-confirm-cancel"
                        aria-label="Dismiss welcome guide"
                        onClick={dismissOnboarding}
                      >
                        Dismiss
                      </button>
                    </div>
                    <p className="empty-state-desc" style={{ maxWidth: "none" }}>
                      Your personal AI workspace is ready. Start by creating a task,
                      planning a mission, or exploring your first research topic.
                    </p>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: "8px", marginTop: "6px" }}>
                      <button
                        type="button"
                        className="create-doc-button"
                        onClick={() => navigateTo("tasks")}
                      >
                        Create your first task
                      </button>
                      <button
                        type="button"
                        className="edit-button"
                        onClick={() => navigateTo("missions")}
                      >
                        Plan your first mission
                      </button>
                      <button
                        type="button"
                        className="edit-button"
                        onClick={() => navigateTo("research")}
                      >
                        Start AI research
                      </button>
                      <button
                        type="button"
                        className="view-button"
                        onClick={() => navigateTo("documents")}
                      >
                        Create your first document
                      </button>
                    </div>
                  </section>
                )}

                <ExecutionSection
                  externalWorkflowId={selectedWorkflowId}
                  chatResetKey={chatResetKey}
                />
              </div>
            )}

            {activeView === "my-day" && (
              <ProactiveSection
                onNavigate={navigateTo}
                onOpenWorkflow={(workflowId) => {
                  setSelectedWorkflowId(workflowId);
                  navigateTo("home");
                }}
              />
            )}

            {activeView === "missions" && (
              <MissionSection
                onNavigate={navigateTo}
                onOpenWorkflow={(workflowId) => {
                  setSelectedWorkflowId(workflowId);
                  navigateTo("home");
                }}
              />
            )}

            {activeView === "tasks" && (
              <section className="workspace-section" aria-label="Tasks">
                <div className="workspace-section-header">
                  <div>
                    <h1 className="workspace-page-title">Tasks</h1>
                    <p className="workspace-page-subtitle">
                      Break down requests into tasks, review details, and manage your task list.
                    </p>
                  </div>
                </div>

                <form className="task-form" onSubmit={handleSubmit} noValidate>
                  <label htmlFor="task-input" className="sr-only">
                    Enter a task
                  </label>
                  <input
                    id="task-input"
                    type="text"
                    className="task-input"
                    placeholder="What would you like to get done?"
                    value={task}
                    onChange={(e) => {
                      setTask(e.target.value);
                      if (errorMessage) setErrorMessage(null);
                    }}
                    disabled={isLoading}
                  />
                  <button
                    type="submit"
                    className="submit-button"
                    disabled={isLoading}
                  >
                    {isLoading ? "Planning..." : "Generate Plan"}
                  </button>
                </form>

                {isLoading && (
                  <div
                    className="loading-banner"
                    role="status"
                    aria-live="polite"
                  >
                    <span className="spinner" aria-hidden="true" />
                    <span>Generating structured plan with Sarvam 105B...</span>
                  </div>
                )}

                {errorMessage && (
                  <div className="error-banner planner-error-banner" role="alert">
                    <div className="planner-error-text">
                      <strong>Unable to generate plan:</strong> {errorMessage}
                    </div>
                    {failedRequest && (
                      <button
                        type="button"
                        className="retry-plan-button"
                        onClick={() => void submitPlanRequest(failedRequest)}
                        disabled={isLoading}
                      >
                        {isLoading ? "Retrying..." : "Retry"}
                      </button>
                    )}
                  </div>
                )}

                {plan && !isLoading && (
                  <section className="plan-section" aria-label="Generated plan">
                    <div className="plan-header">
                      <h2 className="plan-title">Execution Plan</h2>
                      {lastRequest && (
                <p className="plan-request">For: &ldquo;{lastRequest}&rdquo;</p>
              )}
            </div>

            <p className="plan-summary">{plan.summary}</p>

            <ol className="steps-list">
              {plan.steps.map((step, index) => {
                const draft = drafts[index];
                const execState = executionStates[index];
                const receipt = execState?.receipt ?? null;
                const sectionLink = TOOL_VIEW_MAP[step.tool];

                return (
                  <li key={`${index}-${step.title}`} className="step-item">
                    <div className="step-number" aria-hidden="true">
                      {index + 1}
                    </div>
                    <div className="step-content">
                      <div className="step-top">
                        <h3 className="step-title">{step.title}</h3>
                        <div className="step-badges">
                          <span className="badge badge-tool">
                            Tool: {step.tool}
                          </span>
                          <span
                            className={`badge ${
                              step.requires_approval
                                ? "badge-approval-required"
                                : "badge-approval-auto"
                            }`}
                          >
                            {step.requires_approval
                              ? "Requires approval"
                              : "No approval needed"}
                          </span>
                        </div>
                      </div>
                      <p className="step-description">{step.description}</p>

                      {sectionLink && (
                        <div className="step-actions">
                          <button
                            type="button"
                            className="step-nav-button"
                            onClick={() => navigateTo(sectionLink.view)}
                          >
                            {sectionLink.label}
                          </button>
                        </div>
                      )}

                      {step.tool === "none" && (
                        <p className="step-clarification" role="note">
                          Clarification or manual input needed — no automatic
                          action will be taken.
                        </p>
                      )}

                      {step.tool === "tasks" && draft && !receipt && (
                        <div className="approval-panel">
                          <p className="approval-heading">
                            Review task details before saving
                          </p>
                          <div className="approval-grid">
                            <label className="field">
                              <span className="field-label">Title</span>
                              <input
                                type="text"
                                className="field-input"
                                value={draft.title}
                                onChange={(e) =>
                                  updateDraft(index, { title: e.target.value })
                                }
                                disabled={execState?.isExecuting}
                              />
                            </label>

                            <label className="field">
                              <span className="field-label">Description</span>
                              <textarea
                                className="field-input field-textarea"
                                rows={2}
                                value={draft.description}
                                onChange={(e) =>
                                  updateDraft(index, {
                                    description: e.target.value,
                                  })
                                }
                                disabled={execState?.isExecuting}
                              />
                            </label>

                            <div className="approval-row">
                              <label className="field">
                                <span className="field-label">
                                  Deadline (optional ISO 8601)
                                </span>
                                <input
                                  type="text"
                                  className="field-input"
                                  placeholder="e.g. 2026-12-26T18:00:00Z"
                                  value={draft.deadline}
                                  onChange={(e) =>
                                    updateDraft(index, {
                                      deadline: e.target.value,
                                    })
                                  }
                                  disabled={execState?.isExecuting}
                                />
                              </label>

                              <label className="field">
                                <span className="field-label">Priority</span>
                                <select
                                  className="field-input"
                                  value={draft.priority}
                                  onChange={(e) =>
                                    updateDraft(index, {
                                      priority: e.target.value as TaskPriority,
                                    })
                                  }
                                  disabled={execState?.isExecuting}
                                >
                                  <option value="low">low</option>
                                  <option value="normal">normal</option>
                                  <option value="high">high</option>
                                </select>
                              </label>
                            </div>
                          </div>

                          {execState?.error && (
                            <div className="step-error" role="alert">
                              {execState.error}
                            </div>
                          )}

                          <button
                            type="button"
                            className="approve-button"
                            onClick={() => handleApproveTask(index)}
                            disabled={execState?.isExecuting}
                          >
                            {execState?.isExecuting
                              ? "Saving task..."
                              : "Approve and create task"}
                          </button>
                        </div>
                      )}

                      {receipt && (
                        <div className="receipt-panel" role="status">
                          <p className="receipt-heading">
                            Task Saved (Execution Receipt)
                          </p>
                          <dl className="receipt-details">
                            <div>
                              <dt>Task ID</dt>
                              <dd>#{receipt.id}</dd>
                            </div>
                            <div>
                              <dt>Title</dt>
                              <dd>{receipt.title}</dd>
                            </div>
                            <div>
                              <dt>Priority</dt>
                              <dd>{receipt.priority}</dd>
                            </div>
                            <div>
                              <dt>Deadline</dt>
                              <dd>{receipt.deadline ?? "None"}</dd>
                            </div>
                            <div>
                              <dt>Saved Status</dt>
                              <dd>{receipt.status}</dd>
                            </div>
                          </dl>
                        </div>
                      )}
                    </div>
                  </li>
                );
              })}
            </ol>
          </section>
        )}

        <section className="saved-tasks-section" aria-label="Task management dashboard">
          <div className="saved-tasks-header">
            <h2 className="plan-title">Task Management Dashboard</h2>
            <span className="saved-count">{savedTasks.length} total</span>
          </div>

          <div className="task-filters" role="tablist" aria-label="Filter tasks">
            <button
              type="button"
              role="tab"
              aria-selected={taskFilter === "all"}
              className={`filter-button ${
                taskFilter === "all" ? "filter-active" : ""
              }`}
              onClick={() => setTaskFilter("all")}
            >
              All ({savedTasks.length})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={taskFilter === "pending"}
              className={`filter-button ${
                taskFilter === "pending" ? "filter-active" : ""
              }`}
              onClick={() => setTaskFilter("pending")}
            >
              Pending ({pendingCount})
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={taskFilter === "completed"}
              className={`filter-button ${
                taskFilter === "completed" ? "filter-active" : ""
              }`}
              onClick={() => setTaskFilter("completed")}
            >
              Completed ({completedCount})
            </button>
          </div>

          {tasksLoading && (
            <p className="saved-empty">Loading saved tasks from SQLite...</p>
          )}

          {tasksError && (
            <div className="error-banner" role="alert">
              <strong>Task action error:</strong> {tasksError}
            </div>
          )}

          {!tasksLoading && savedTasks.length === 0 && (
            <div className="empty-state-card">
              <p className="empty-state-title">Create your first task</p>
              <p className="empty-state-desc">
                Use the planner above to break down a goal and approve a task to save it here.
              </p>
            </div>
          )}

          {!tasksLoading &&
            savedTasks.length > 0 &&
            filteredTasks.length === 0 && (
              <p className="saved-empty">
                No {taskFilter} tasks right now.
              </p>
            )}

          {!tasksLoading && filteredTasks.length > 0 && (
            <ul className="saved-tasks-list">
              {filteredTasks.map((saved) => {
                const pendingAction = taskActionPending[saved.id];
                const isBusy = Boolean(pendingAction);
                const isConfirmingDelete = confirmDeleteId === saved.id;
                const isEditing = editingTaskId === saved.id && editDraft !== null;

                return (
                  <li
                    key={saved.id}
                    className={`saved-task-card ${
                      saved.status === "completed"
                        ? "saved-task-completed"
                        : ""
                    }`}
                  >
                    <div className="saved-task-header-row">
                      <div className="saved-task-top">
                        <span className="saved-task-id">#{saved.id}</span>
                        <h3 className="step-title">{saved.title}</h3>
                      </div>
                      <span
                        className={`badge ${
                          saved.status === "completed"
                            ? "badge-status-completed"
                            : "badge-status-pending"
                        }`}
                      >
                        {saved.status}
                      </span>
                    </div>

                    {!isEditing ? (
                      <>
                        {saved.description && (
                          <p className="step-description">
                            {saved.description}
                          </p>
                        )}

                        <dl className="receipt-details saved-task-meta">
                          <div>
                            <dt>Priority</dt>
                            <dd>{saved.priority}</dd>
                          </div>
                          <div>
                            <dt>Deadline</dt>
                            <dd>{saved.deadline ?? "None"}</dd>
                          </div>
                          <div>
                            <dt>Status</dt>
                            <dd>{saved.status}</dd>
                          </div>
                        </dl>

                        <div className="saved-task-actions">
                          {saved.status === "pending" && (
                            <button
                              type="button"
                              className="complete-button"
                              onClick={() => handleCompleteTask(saved.id)}
                              disabled={isBusy}
                            >
                              {pendingAction === "completing"
                                ? "Completing..."
                                : "Mark completed"}
                            </button>
                          )}

                          <button
                            type="button"
                            className="edit-button"
                            onClick={() => startEditingTask(saved)}
                            disabled={isBusy}
                          >
                            Edit
                          </button>

                          {!isConfirmingDelete ? (
                            <button
                              type="button"
                              className="delete-button"
                              onClick={() => setConfirmDeleteId(saved.id)}
                              disabled={isBusy}
                            >
                              Delete
                            </button>
                          ) : (
                            <div className="delete-confirm">
                              <span className="delete-confirm-text">
                                Delete this task?
                              </span>
                              <button
                                type="button"
                                className="delete-confirm-yes"
                                onClick={() => handleDeleteTask(saved.id)}
                                disabled={isBusy}
                              >
                                {pendingAction === "deleting"
                                  ? "Deleting..."
                                  : "Yes, delete"}
                              </button>
                              <button
                                type="button"
                                className="delete-confirm-cancel"
                                onClick={() => setConfirmDeleteId(null)}
                                disabled={isBusy}
                              >
                                Cancel
                              </button>
                            </div>
                          )}
                        </div>
                      </>
                    ) : (
                      <div className="edit-panel">
                        <div className="approval-grid">
                          <label className="field">
                            <span className="field-label">Title</span>
                            <input
                              type="text"
                              className="field-input"
                              value={editDraft.title}
                              onChange={(e) => {
                                setEditDraft({
                                  ...editDraft,
                                  title: e.target.value,
                                });
                                if (editError) setEditError(null);
                              }}
                              disabled={isBusy}
                            />
                          </label>

                          <label className="field">
                            <span className="field-label">Description</span>
                            <textarea
                              className="field-input field-textarea"
                              rows={2}
                              value={editDraft.description}
                              onChange={(e) => {
                                setEditDraft({
                                  ...editDraft,
                                  description: e.target.value,
                                });
                                if (editError) setEditError(null);
                              }}
                              disabled={isBusy}
                            />
                          </label>

                          <div className="approval-row">
                            <label className="field">
                              <span className="field-label">
                                Deadline (optional ISO 8601)
                              </span>
                              <input
                                type="text"
                                className="field-input"
                                placeholder="e.g. 2026-12-26T18:00:00Z"
                                value={editDraft.deadline}
                                onChange={(e) => {
                                  setEditDraft({
                                    ...editDraft,
                                    deadline: e.target.value,
                                  });
                                  if (editError) setEditError(null);
                                }}
                                disabled={isBusy}
                              />
                            </label>

                            <label className="field">
                              <span className="field-label">Priority</span>
                              <select
                                className="field-input"
                                value={editDraft.priority}
                                onChange={(e) => {
                                  setEditDraft({
                                    ...editDraft,
                                    priority: e.target.value as TaskPriority,
                                  });
                                  if (editError) setEditError(null);
                                }}
                                disabled={isBusy}
                              >
                                <option value="low">low</option>
                                <option value="normal">normal</option>
                                <option value="high">high</option>
                              </select>
                            </label>
                          </div>
                        </div>

                        {editError && (
                          <div className="step-error" role="alert">
                            {editError}
                          </div>
                        )}

                        <div className="saved-task-actions">
                          <button
                            type="button"
                            className="save-button"
                            onClick={() => handleSaveEdit(saved)}
                            disabled={isBusy}
                          >
                            {pendingAction === "saving"
                              ? "Saving..."
                              : "Save changes"}
                          </button>
                          <button
                            type="button"
                            className="delete-confirm-cancel"
                            onClick={cancelEditingTask}
                            disabled={isBusy}
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </section>
              </section>
            )}

            {activeView === "documents" && <DocumentsSection />}

            {activeView === "email" && <EmailSection />}

            {activeView === "research" && <ResearchSection />}

            {activeView === "calendar" && <CalendarSection />}

            {activeView === "reminders" && <RemindersSection />}

            {activeView === "goals" && <GoalsSection />}

            {activeView === "executions" && (
              <RecentExecutionsView
                onOpenWorkflow={(workflowId) => {
                  setSelectedWorkflowId(workflowId);
                  navigateTo("home");
                }}
              />
            )}

            {activeView === "history" && <ActivityHistoryView />}

            {activeView === "settings" && (
              <SettingsView
                theme={theme}
                onSetTheme={setTheme}
                connectionStatus={connectionStatus}
                backendApp={backendApp}
              />
            )}
          </div>
        </main>
      </div>
    </div>
  );
}
