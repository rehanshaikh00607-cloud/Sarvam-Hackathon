import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import db, main
from backend.app.schemas import (
    MissionApproveStepRequest,
    MissionCreateRequest,
    MissionPlanStep,
    WorkflowPlanResponse,
    WorkflowPlanStep,
)
from backend.app.services import (
    auth_service,
    mission_service,
    proactive_service,
    tool_registry,
    workflow_service,
)

os.environ.setdefault("DATABASE_URL", "")


class WorkflowAndToolTenantIsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmp_dir.name) / "test_wf_tool_isolation.db"
        db.init_db()

        self._env_backup = {
            k: os.environ.get(k)
            for k in ("DOIT_ENV", "DOIT_ALLOW_SIGNUP", "DOIT_OWNER_PASSWORD_HASH", "DOIT_SESSION_SECRET")
        }
        os.environ.pop("DOIT_ENV", None)
        os.environ.pop("DOIT_ALLOW_SIGNUP", None)
        os.environ["DOIT_OWNER_PASSWORD_HASH"] = auth_service.hash_password(
            "OwnerStrongPass!2026", iterations=100_000
        )
        os.environ["DOIT_SESSION_SECRET"] = "test-wf-tool-isolation-secret-32-chars"
        auth_service.reset_login_rate_limits()

        self.client_a = TestClient(main.app)
        self.client_b = TestClient(main.app)
        reg_a = self.client_a.post(
            "/api/auth/register",
            json={"email": "wfa@example.com", "password": "UserAStrongPass!2026"},
        )
        self.assertEqual(reg_a.status_code, 201)
        self.user_a_id = reg_a.json()["user"]["id"]

        reg_b = self.client_b.post(
            "/api/auth/register",
            json={"email": "wfb@example.com", "password": "UserBStrongPass!2026"},
        )
        self.assertEqual(reg_b.status_code, 201)
        self.user_b_id = reg_b.json()["user"]["id"]

    def tearDown(self) -> None:
        auth_service.reset_login_rate_limits()
        db.DB_PATH = self._orig_db_path
        for k, v in self._env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp_dir.cleanup()

    def test_tool_registry_fails_closed_without_authenticated_user_id(self) -> None:
        # Even if an owner row exists in DB, tool_registry must NEVER fall back to owner
        with self.assertRaises(tool_registry.ToolExecutionError):
            tool_registry.execute_registered_tool(
                "create_task",
                {"title": "Should fail"},
                context={},
            )
        with self.assertRaises(tool_registry.ToolExecutionError):
            tool_registry.execute_registered_tool(
                "create_reminder",
                {"title": "Should fail", "remind_at": "2026-12-28T09:00:00Z", "timezone": "UTC"},
                context={"user_id": None},
            )

    def test_workflows_strict_tenant_isolation_and_tool_ownership(self) -> None:
        mocked_plan = WorkflowPlanResponse(
            needs_clarification=False,
            goal="Create User A task",
            steps=[
                WorkflowPlanStep(
                    step_number=1,
                    tool_name="create_task",
                    description="Create task for User A",
                    inputs={"title": "Workflow Task A", "priority": "high"},
                    depends_on=[],
                    requires_approval=True,
                )
            ],
        )
        with patch(
            "backend.app.services.sarvam_service.generate_workflow_plan",
            return_value=mocked_plan,
        ):
            wf_resp = self.client_a.post(
                "/api/workflows",
                json={"instruction": "Create a task for me", "auto_run": True},
            )
        self.assertEqual(wf_resp.status_code, 201)
        wf_a = wf_resp.json()
        wf_a_id = wf_a["id"]
        step_a_id = wf_a["steps"][0]["id"]
        self.assertEqual(wf_a["status"], "awaiting_approval")

        # User B cannot see or mutate User A's workflow
        self.assertEqual(self.client_b.get("/api/workflows").json(), [])
        self.assertEqual(self.client_b.get(f"/api/workflows/{wf_a_id}").status_code, 404)
        self.assertEqual(self.client_b.post(f"/api/workflows/{wf_a_id}/run").status_code, 404)
        self.assertEqual(
            self.client_b.post(
                f"/api/workflows/{wf_a_id}/steps/{step_a_id}/approve",
                json={"approved": True},
            ).status_code,
            404,
        )
        self.assertEqual(self.client_b.post(f"/api/workflows/{wf_a_id}/cancel").status_code, 404)
        self.assertEqual(
            self.client_b.post(f"/api/workflows/{wf_a_id}/steps/{step_a_id}/retry").status_code,
            404,
        )

        # User A approves -> task is created strictly under User A, invisible to User B
        app_resp = self.client_a.post(
            f"/api/workflows/{wf_a_id}/steps/{step_a_id}/approve",
            json={"approved": True},
        )
        self.assertEqual(app_resp.status_code, 200)
        self.assertEqual(app_resp.json()["status"], "completed")
        self.assertEqual(len(self.client_a.get("/api/tasks").json()), 1)
        self.assertEqual(self.client_b.get("/api/tasks").json(), [])

    def test_missions_strict_tenant_isolation_and_step_execution_ownership(self) -> None:
        m_resp = self.client_a.post(
            "/api/missions",
            json={
                "title": "User A Mission",
                "objective": "Create a reminder",
                "auto_start": False,
                "steps": [
                    {
                        "step_number": 1,
                        "title": "Set reminder",
                        "description": "Create reminder for User A",
                        "tool_name": "create_reminder",
                        "inputs": {
                            "title": "Mission Reminder A",
                            "remind_at": "2026-12-28T10:00:00Z",
                            "timezone": "UTC",
                        },
                        "depends_on": [],
                        "requires_approval": True,
                    }
                ],
            },
        )
        self.assertEqual(m_resp.status_code, 201)
        m_a = m_resp.json()
        m_a_id = m_a["id"]
        step_a_id = m_a["steps"][0]["id"]

        # User B cannot list, view, edit, start, approve, retry, pause, resume, cancel, or delete User A's mission
        self.assertEqual(self.client_b.get("/api/missions").json(), [])
        self.assertEqual(self.client_b.get(f"/api/missions/{m_a_id}").status_code, 404)
        self.assertEqual(
            self.client_b.patch(
                f"/api/missions/{m_a_id}/steps/{step_a_id}",
                json={"title": "Hacked"},
            ).status_code,
            404,
        )
        self.assertEqual(self.client_b.post(f"/api/missions/{m_a_id}/start").status_code, 404)
        self.assertEqual(
            self.client_b.post(
                f"/api/missions/{m_a_id}/steps/{step_a_id}/approve",
                json={"approved": True},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client_b.post(f"/api/missions/{m_a_id}/steps/{step_a_id}/retry").status_code,
            404,
        )
        self.assertEqual(self.client_b.post(f"/api/missions/{m_a_id}/pause").status_code, 404)
        self.assertEqual(self.client_b.post(f"/api/missions/{m_a_id}/resume").status_code, 404)
        self.assertEqual(self.client_b.post(f"/api/missions/{m_a_id}/cancel").status_code, 404)
        self.assertEqual(self.client_b.delete(f"/api/missions/{m_a_id}").status_code, 404)

        # User A starts & approves -> reminder created under User A only
        self.assertEqual(self.client_a.post(f"/api/missions/{m_a_id}/start").status_code, 200)
        app_m = self.client_a.post(
            f"/api/missions/{m_a_id}/steps/{step_a_id}/approve",
            json={"approved": True},
        )
        self.assertEqual(app_m.status_code, 200)
        self.assertEqual(app_m.json()["status"], "completed")
        self.assertEqual(len(self.client_a.get("/api/reminders").json()), 1)
        self.assertEqual(self.client_b.get("/api/reminders").json(), [])

    def test_all_six_tools_fail_closed_without_user_id(self) -> None:
        cases = [
            ("web_research", {"query": "FastAPI"}),
            ("create_task", {"title": "Task"}),
            ("create_document", {"title": "Doc", "content": "Body"}),
            ("draft_email", {"recipient": "a@b.com", "subject": "Hi", "body": "Hello"}),
            (
                "manage_calendar",
                {
                    "title": "Meet",
                    "start_datetime": "2026-12-28T10:00:00Z",
                    "end_datetime": "2026-12-28T11:00:00Z",
                },
            ),
            (
                "create_reminder",
                {"title": "Rem", "remind_at": "2026-12-28T10:00:00Z", "timezone": "UTC"},
            ),
        ]
        for tool_name, raw_input in cases:
            with self.subTest(tool=tool_name):
                with self.assertRaises(tool_registry.ToolExecutionError):
                    tool_registry.execute_registered_tool(tool_name, raw_input, context={})

    def test_background_workflow_and_mission_retain_user_identity_and_reject_foreign(self) -> None:
        # Simulate background/detached execution outside an HTTP request
        wf = workflow_service.create_workflow_from_plan(
            instruction="Background task",
            goal="BG Goal",
            steps=[
                WorkflowPlanStep(
                    step_number=1,
                    tool_name="create_task",
                    description="Create task without approval pause",
                    inputs={"title": "BG Task A", "priority": "normal"},
                    depends_on=[],
                    requires_approval=False,
                )
            ],
            auto_run=False,
            user_id=self.user_a_id,
        )
        # Running under User B must fail closed
        with self.assertRaises(ValueError):
            workflow_service.run_workflow(wf.id, user_id=self.user_b_id)

        # Running under User A pauses at approval gate; approving as User B fails closed
        ran = workflow_service.run_workflow(wf.id, user_id=self.user_a_id)
        self.assertEqual(ran.status, "awaiting_approval")
        with self.assertRaises(ValueError):
            workflow_service.approve_workflow_step(
                wf.id, ran.steps[0].id, approved=True, user_id=self.user_b_id
            )
        completed_wf = workflow_service.approve_workflow_step(
            wf.id, ran.steps[0].id, approved=True, user_id=self.user_a_id
        )
        self.assertEqual(completed_wf.status, "completed")
        self.assertEqual(len(self.client_a.get("/api/tasks").json()), 1)
        self.assertEqual(self.client_b.get("/api/tasks").json(), [])

        # Mission created & started in background retains User A identity
        mission = mission_service.create_mission(
            MissionCreateRequest(
                title="BG Mission A",
                objective="Create reminder",
                auto_start=False,
                steps=[
                    MissionPlanStep(
                        step_number=1,
                        title="BG Reminder",
                        description="Create reminder",
                        tool_name="create_reminder",
                        inputs={
                            "title": "BG Reminder A",
                            "remind_at": "2026-12-28T12:00:00Z",
                            "timezone": "UTC",
                        },
                        depends_on=[],
                        requires_approval=True,
                    )
                ],
            ),
            user_id=self.user_a_id,
        )
        with self.assertRaises(LookupError):
            mission_service.start_mission(mission.id, user_id=self.user_b_id)
        started = mission_service.start_mission(mission.id, user_id=self.user_a_id)
        self.assertEqual(started.status, "awaiting_approval")
        with self.assertRaises(LookupError):
            mission_service.approve_mission_step(
                mission.id,
                started.steps[0].id,
                MissionApproveStepRequest(approved=True),
                user_id=self.user_b_id,
            )
        completed_m = mission_service.approve_mission_step(
            mission.id,
            started.steps[0].id,
            MissionApproveStepRequest(approved=True),
            user_id=self.user_a_id,
        )
        self.assertEqual(completed_m.status, "completed")
        self.assertEqual(len(self.client_a.get("/api/reminders").json()), 1)
        self.assertEqual(self.client_b.get("/api/reminders").json(), [])

    def test_proactive_briefing_insights_settings_and_workspace_context_isolated(self) -> None:
        # User A has a pending task, overdue reminder, and failed workflow
        self.client_a.post(
            "/api/tasks",
            json={"title": "User A Secret Task", "priority": "high"},
        )
        rem_a = self.client_a.post(
            "/api/reminders",
            json={
                "title": "User A Overdue Rem",
                "remind_at": "2026-12-25T08:00:00Z",
                "timezone": "UTC",
            },
        ).json()
        with db.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO agent_workflows (
                    user_id, user_instruction, goal, status, created_at, updated_at
                )
                VALUES (?, 'A failed wf', 'A Secret Failed Goal', 'failed', '2026-12-26T00:00:00Z', '2026-12-26T00:00:00Z')
                """,
                (self.user_a_id,),
            )

        # User A and User B have independent proactive settings
        self.client_a.patch(
            "/api/agent/proactive/settings",
            json={"enabled": True, "suggestion_frequency": "high", "preferred_language": "hi-IN"},
        )
        self.client_b.patch(
            "/api/agent/proactive/settings",
            json={"enabled": True, "suggestion_frequency": "low", "preferred_language": "en-IN"},
        )
        self.assertEqual(
            self.client_a.get("/api/agent/proactive/settings").json()["preferred_language"],
            "hi-IN",
        )
        self.assertEqual(
            self.client_b.get("/api/agent/proactive/settings").json()["preferred_language"],
            "en-IN",
        )

        # User B's briefing & insights must contain ZERO User A tasks, reminders, or failed workflows
        brief_b = self.client_b.get(
            "/api/agent/briefing",
            params={"local_now": "2026-12-26T12:00:00Z"},
        ).json()
        self.assertEqual(brief_b["failed_workflows"], [])
        self.assertEqual(brief_b["overdue_items"], [])
        self.assertEqual(brief_b["priority_items"], [])

        insights_b = self.client_b.get(
            "/api/agent/insights",
            params={"local_now": "2026-12-26T12:00:00Z"},
        ).json()
        self.assertEqual(insights_b, [])

        # User B dismissing an insight_id does not dismiss it for User A
        iid = f"overdue-reminder-{rem_a['id']}"
        self.assertEqual(
            self.client_b.post(f"/api/agent/insights/{iid}/dismiss").status_code,
            200,
        )
        insights_a = self.client_a.get(
            "/api/agent/insights",
            params={"local_now": "2026-12-26T12:00:00Z"},
        ).json()
        self.assertTrue(any(i["id"] == iid for i in insights_a))

        # Workspace context builder for User B must never leak User A's tasks
        ctx_b = workflow_service._build_workspace_context(
            "2026-12-26T12:00:00Z", user_id=self.user_b_id
        )
        self.assertNotIn("User A Secret Task", ctx_b)

        # proactive_service direct calls without user_id must fail closed
        with self.assertRaises(TypeError):
            proactive_service.get_settings()  # type: ignore[call-arg]


if __name__ == "__main__":
    unittest.main()
