import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import db, main
from backend.app.schemas import (
    CalendarEventCreate,
    GoalBreakdownResponse,
    GoalBreakdownStep,
    GoalCreate,
    GoalStepCreate,
    MemoryCreate,
    MissionCreateRequest,
    MissionPlanResponse,
    MissionPlanStep,
    ReminderCreate,
    TaskCreate,
    WorkflowPlanResponse,
    WorkflowPlanStep,
)
from backend.app.services import (
    auth_service,
    calendar_service,
    document_service,
    email_service,
    goal_service,
    memory_service,
    mission_service,
    proactive_service,
    reminder_service,
    task_service,
    workflow_service,
)

os.environ.setdefault("DATABASE_URL", "")


class Security262DVerificationTests(unittest.TestCase):
    """Independent end-to-end multi-tenant security verification for Step 26.2D."""

    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmp_dir.name) / "test_sec_26_2d.db"
        db.init_db()

        self._env_backup = {
            k: os.environ.get(k)
            for k in (
                "DOIT_ENV",
                "DOIT_ALLOW_SIGNUP",
                "DOIT_OWNER_PASSWORD_HASH",
                "DOIT_OWNER_EMAIL",
                "DOIT_SESSION_SECRET",
            )
        }
        os.environ.pop("DOIT_ENV", None)
        os.environ.pop("DOIT_ALLOW_SIGNUP", None)
        os.environ.pop("DOIT_OWNER_EMAIL", None)
        os.environ["DOIT_OWNER_PASSWORD_HASH"] = auth_service.hash_password(
            "OwnerStrongPass!2026", iterations=100_000
        )
        os.environ["DOIT_SESSION_SECRET"] = "test-sec-26-2d-secret-32-chars-min"
        auth_service.reset_login_rate_limits()

        self.client_a = TestClient(main.app)
        self.client_b = TestClient(main.app)

        reg_a = self.client_a.post(
            "/api/auth/register",
            json={"email": "seca@example.com", "password": "UserAStrongPass!2026"},
        )
        self.assertEqual(reg_a.status_code, 201)
        self.user_a_id = int(reg_a.json()["user"]["id"])

        reg_b = self.client_b.post(
            "/api/auth/register",
            json={"email": "secb@example.com", "password": "UserBStrongPass!2026"},
        )
        self.assertEqual(reg_b.status_code, 201)
        self.user_b_id = int(reg_b.json()["user"]["id"])

    def tearDown(self) -> None:
        for k, val in self._env_backup.items():
            if val is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = val
        db.DB_PATH = self._orig_db_path
        self._tmp_dir.cleanup()

    def test_ai_context_isolation_across_planner_mission_goal_and_briefing(self) -> None:
        # Seed User A with sensitive memories, tasks, calendar events, and goals
        memory_service.create_memory(
            MemoryCreate(
                memory_type="project",
                content="User A confidential project Apollo launch",
                language="en-IN",
            ),
            user_id=self.user_a_id,
        )
        task_service.create_task(
            TaskCreate(title="User A secret task Apollo", priority="high"),
            user_id=self.user_a_id,
        )
        calendar_service.create_event(
            CalendarEventCreate(
                title="User A private board meeting",
                start_datetime="2026-12-27T10:00:00+00:00",
                end_datetime="2026-12-27T11:00:00+00:00",
            ),
            user_id=self.user_a_id,
        )
        goal_service.create_goal(
            GoalCreate(
                title="User A secret goal Apollo",
                steps=[GoalStepCreate(title="Step 1")],
            ),
            user_id=self.user_a_id,
        )

        # 1. Workflow planner for User B must NOT receive User A's memory or workspace context
        captured_wf: dict[str, object] = {}

        def _fake_wf_plan(*args, **kwargs):
            captured_wf["memory_context"] = kwargs.get("memory_context")
            captured_wf["workspace_context"] = kwargs.get("workspace_context")
            return WorkflowPlanResponse(
                goal="B task",
                needs_clarification=False,
                steps=[
                    WorkflowPlanStep(
                        step_number=1,
                        tool_name="create_task",
                        description="Create B task",
                        inputs={"title": "B task"},
                        depends_on=[],
                        requires_approval=False,
                    )
                ],
            )

        with patch.object(main.sarvam_service if hasattr(main, "sarvam_service") else workflow_service.sarvam_service, "generate_workflow_plan", side_effect=_fake_wf_plan):
            res = self.client_b.post(
                "/api/agent/workflows/plan",
                json={"instruction": "Check Apollo project meeting", "local_now": "2026-12-27T08:00:00+00:00"},
            )
        self.assertEqual(res.status_code, 200)
        self.assertIsNone(captured_wf["memory_context"])
        self.assertIsNone(captured_wf["workspace_context"])

        # 2. Mission planner for User B must NOT receive User A's memory or workspace context
        captured_m: dict[str, object] = {}

        def _fake_mission_plan(*args, **kwargs):
            captured_m["memory_context"] = kwargs.get("memory_context")
            captured_m["workspace_context"] = kwargs.get("workspace_context")
            return MissionPlanResponse(
                title="B mission",
                needs_clarification=False,
                steps=[
                    MissionPlanStep(
                        step_number=1,
                        title="Create B task",
                        description="Create B task",
                        tool_name="create_task",
                        inputs={"title": "B task"},
                        depends_on=[],
                        requires_approval=False,
                    )
                ],
            )

        with patch.object(mission_service.sarvam_service, "generate_mission_plan", side_effect=_fake_mission_plan):
            res_m = self.client_b.post(
                "/api/missions/plan",
                json={"objective": "Check Apollo project meeting", "local_now": "2026-12-27T08:00:00+00:00"},
            )
        self.assertEqual(res_m.status_code, 200)
        self.assertIsNone(captured_m["memory_context"])
        self.assertIsNone(captured_m["workspace_context"])

        # 3. Goal planner for User B must NOT receive User A's memory context
        captured_g: dict[str, object] = {}

        def _fake_goal_plan(*args, **kwargs):
            captured_g["memory_context"] = kwargs.get("memory_context")
            return GoalBreakdownResponse(
                title="B goal",
                steps=[GoalBreakdownStep(title="M1", position=1)],
            )

        with patch.object(goal_service.sarvam_service, "generate_goal_breakdown", side_effect=_fake_goal_plan):
            res_g = self.client_b.post(
                "/api/goals/plan",
                json={"instruction": "Launch Apollo"},
            )
        self.assertEqual(res_g.status_code, 200)
        self.assertIsNone(captured_g["memory_context"])

        # 4. Proactive briefing & insights for User B must contain 0 items from User A
        briefing_b = self.client_b.get(
            "/api/agent/briefing",
            params={"local_now": "2026-12-27T08:00:00+00:00"},
        )
        self.assertEqual(briefing_b.status_code, 200)
        b_json = briefing_b.json()
        self.assertEqual(b_json["todays_events"], [])
        self.assertEqual(b_json["pending_tasks"], [])
        self.assertEqual(b_json["active_goals"], [])
        self.assertEqual(b_json["project_context"], [])
        self.assertEqual(self.client_b.get("/api/agent/insights").json(), [])

    def test_auth_session_spoofing_and_token_lifecycle(self) -> None:
        # 1. Spoofing user_id via query param, header, or body cannot override session
        t_a = task_service.create_task(TaskCreate(title="A only task"), user_id=self.user_a_id)
        spoof_get = self.client_b.get(
            f"/api/tasks/{t_a.id}?user_id={self.user_a_id}",
            headers={"X-User-Id": str(self.user_a_id)},
        )
        self.assertEqual(spoof_get.status_code, 404)

        spoof_create = self.client_b.post(
            f"/api/tasks?user_id={self.user_a_id}",
            headers={"X-User-Id": str(self.user_a_id)},
            json={"title": "B created task", "user_id": self.user_a_id},
        )
        self.assertEqual(spoof_create.status_code, 201)
        # Task must belong to B, not A
        self.assertEqual(len(task_service.list_tasks(user_id=self.user_a_id)), 1)
        self.assertEqual(len(task_service.list_tasks(user_id=self.user_b_id)), 1)

        # 2. Tampered cookie & expired token rejected
        anon = TestClient(main.app)
        anon.cookies.set(auth_service.SESSION_COOKIE_NAME, "tampered.token.value")
        self.assertEqual(anon.get("/api/tasks").status_code, 401)

        expired = auth_service.create_session_token(
            subject=str(self.user_a_id),
            token_version=1,
            role="user",
            secret=os.environ["DOIT_SESSION_SECRET"],
            ttl_seconds=-10,
        )
        anon.cookies.set(auth_service.SESSION_COOKIE_NAME, expired)
        self.assertEqual(anon.get("/api/tasks").status_code, 401)

        # 3. logout-all increments token_version and invalidates existing sessions
        old_token = self.client_a.cookies.get(auth_service.SESSION_COOKIE_NAME)
        self.assertIsNotNone(old_token)
        logout_all = self.client_a.post("/api/auth/logout-all")
        self.assertEqual(logout_all.status_code, 200)
        anon.cookies.set(auth_service.SESSION_COOKIE_NAME, old_token or "")
        self.assertEqual(anon.get("/api/tasks").status_code, 401)

        # 4. Inactive user rejected
        with db.get_connection() as conn:
            conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (self.user_b_id,))
        self.assertEqual(self.client_b.get("/api/tasks").status_code, 401)

        # 5. Cross-origin CSRF blocked
        csrf = self.client_a.post(
            "/api/auth/login",
            headers={"Origin": "https://evil.example"},
            json={"email": "seca@example.com", "password": "UserAStrongPass!2026"},
        )
        self.assertEqual(csrf.status_code, 403)

    def test_cross_tenant_non_disclosure_across_resources(self) -> None:
        # Create one of each resource for User A
        t = task_service.create_task(TaskCreate(title="A task"), user_id=self.user_a_id)
        d = document_service.create_document(
            document_service.DocumentCreate(title="A doc", content="Secret", document_type="note"),
            user_id=self.user_a_id,
        )
        e = email_service.create_email_draft(
            email_service.EmailDraftCreate(recipient="a@example.com", subject="A sub", body="Secret"),
            user_id=self.user_a_id,
        )
        r = reminder_service.create_reminder(
            ReminderCreate(title="A rem", remind_at="2026-12-28T09:00:00+00:00", timezone="UTC"),
            user_id=self.user_a_id,
        )
        c = calendar_service.create_event(
            CalendarEventCreate(
                title="A cal",
                start_datetime="2026-12-28T10:00:00+00:00",
                end_datetime="2026-12-28T11:00:00+00:00",
            ),
            user_id=self.user_a_id,
        )
        m = memory_service.create_memory(
            MemoryCreate(memory_type="fact", content="A fact"),
            user_id=self.user_a_id,
        )
        g = goal_service.create_goal(
            GoalCreate(title="A goal", steps=[GoalStepCreate(title="S1")]),
            user_id=self.user_a_id,
        )
        wf = workflow_service.create_workflow_from_plan(
            instruction="A wf",
            goal="A wf",
            steps=[
                WorkflowPlanStep(
                    step_number=1,
                    tool_name="create_task",
                    description="Create task",
                    inputs={"title": "WF task"},
                    depends_on=[],
                    requires_approval=False,
                )
            ],
            auto_run=False,
            user_id=self.user_a_id,
        )
        mis = mission_service.create_mission(
            MissionCreateRequest(
                title="A mission",
                objective="A mission",
                auto_start=False,
                steps=[
                    MissionPlanStep(
                        step_number=1,
                        title="S1",
                        description="S1",
                        tool_name="create_task",
                        inputs={"title": "M task"},
                        depends_on=[],
                        requires_approval=False,
                    )
                ],
            ),
            user_id=self.user_a_id,
        )

        # User B probing existing A IDs vs non-existent IDs must receive identical 404s
        probes = [
            ("GET", f"/api/tasks/{t.id}", "/api/tasks/999999", None),
            ("DELETE", f"/api/tasks/{t.id}", "/api/tasks/999999", None),
            ("GET", f"/api/documents/{d.id}", "/api/documents/999999", None),
            ("DELETE", f"/api/documents/{d.id}", "/api/documents/999999", None),
            ("GET", f"/api/emails/{e.id}", "/api/emails/999999", None),
            ("DELETE", f"/api/emails/{e.id}", "/api/emails/999999", None),
            ("GET", f"/api/reminders/{r.id}", "/api/reminders/999999", None),
            ("DELETE", f"/api/reminders/{r.id}", "/api/reminders/999999", None),
            ("GET", f"/api/calendar/events/{c.id}", "/api/calendar/events/999999", None),
            ("DELETE", f"/api/calendar/events/{c.id}", "/api/calendar/events/999999", None),
            ("GET", f"/api/memories/{m.id}", "/api/memories/999999", None),
            ("DELETE", f"/api/memories/{m.id}", "/api/memories/999999", None),
            ("GET", f"/api/goals/{g.id}", "/api/goals/999999", None),
            ("GET", f"/api/workflows/{wf.id}", "/api/workflows/999999", None),
            ("POST", f"/api/workflows/{wf.id}/run", "/api/workflows/999999/run", None),
            ("GET", f"/api/missions/{mis.id}", "/api/missions/999999", None),
            ("POST", f"/api/missions/{mis.id}/start", "/api/missions/999999/start", None),
            ("DELETE", f"/api/missions/{mis.id}", "/api/missions/999999", None),
        ]
        for method, real_path, missing_path, body in probes:
            r_real = self.client_b.request(method, real_path, json=body)
            r_miss = self.client_b.request(method, missing_path, json=body)
            self.assertEqual(r_real.status_code, 404, f"{method} {real_path} -> {r_real.status_code}")
            self.assertEqual(r_miss.status_code, 404, f"{method} {missing_path} -> {r_miss.status_code}")


if __name__ == "__main__":
    unittest.main()
