import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import db, main
from backend.app.schemas import (
    CalendarEventCreate,
    DocumentGenerateResponse,
    EmailGenerateResponse,
    GoalCreate,
    GoalStepCreate,
    MemoryCreate,
    MissionCreateRequest,
    MissionPlanStep,
    TaskCreate,
    WorkflowPlanStep,
)
from backend.app.services import (
    auth_service,
    calendar_service,
    goal_service,
    memory_service,
    mission_service,
    task_service,
    workflow_service,
)

os.environ.setdefault("DATABASE_URL", "")


class AdversarialTenantIsolationTests(unittest.TestCase):
    """Step 28.2 adversarial cross-tenant & IDOR attack tests."""

    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmp_dir.name) / "test_adversarial_28_2.db"
        db.init_db()

        self._env_backup = {
            k: os.environ.get(k)
            for k in (
                "DOIT_ENV",
                "DOIT_ALLOW_SIGNUP",
                "DOIT_OWNER_PASSWORD_HASH",
                "DOIT_SESSION_SECRET",
            )
        }
        os.environ.pop("DOIT_ENV", None)
        os.environ.pop("DOIT_ALLOW_SIGNUP", None)
        os.environ["DOIT_OWNER_PASSWORD_HASH"] = auth_service.hash_password(
            "OwnerStrongPass!2026", iterations=100_000
        )
        os.environ["DOIT_SESSION_SECRET"] = "test-adv-28-2-secret-32-chars-min"
        auth_service.reset_login_rate_limits()

        self.client_a = TestClient(main.app)
        self.client_b = TestClient(main.app)

        reg_a = self.client_a.post(
            "/api/auth/register",
            json={"email": "adva@example.com", "password": "UserAStrongPass!2026"},
        )
        self.assertEqual(reg_a.status_code, 201)
        self.user_a_id = int(reg_a.json()["user"]["id"])

        reg_b = self.client_b.post(
            "/api/auth/register",
            json={"email": "advb@example.com", "password": "UserBStrongPass!2026"},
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

    def test_idor_mix_and_match_parent_and_child_step_ids_rejected(self) -> None:
        # User A creates goal, workflow, and mission
        g_a = goal_service.create_goal(
            GoalCreate(title="A Goal", steps=[GoalStepCreate(title="A Step")]),
            user_id=self.user_a_id,
        )
        g_b = goal_service.create_goal(
            GoalCreate(title="B Goal", steps=[GoalStepCreate(title="B Step")]),
            user_id=self.user_b_id,
        )
        wf_a = workflow_service.create_workflow_from_plan(
            instruction="A wf",
            goal="A wf",
            steps=[
                WorkflowPlanStep(
                    step_number=1,
                    tool_name="create_document",
                    description="A doc",
                    inputs={"title": "A", "content": "A", "document_type": "note"},
                    depends_on=[],
                    requires_approval=True,
                )
            ],
            auto_run=True,
            user_id=self.user_a_id,
        )
        wf_b = workflow_service.create_workflow_from_plan(
            instruction="B wf",
            goal="B wf",
            steps=[
                WorkflowPlanStep(
                    step_number=1,
                    tool_name="create_document",
                    description="B doc",
                    inputs={"title": "B", "content": "B", "document_type": "note"},
                    depends_on=[],
                    requires_approval=True,
                )
            ],
            auto_run=True,
            user_id=self.user_b_id,
        )
        m_a = mission_service.create_mission(
            MissionCreateRequest(
                title="A Mission",
                objective="A Mission",
                auto_start=False,
                steps=[
                    MissionPlanStep(
                        step_number=1,
                        title="A S1",
                        description="A S1",
                        tool_name="create_task",
                        inputs={"title": "A"},
                        depends_on=[],
                        requires_approval=True,
                    )
                ],
            ),
            user_id=self.user_a_id,
        )
        m_b = mission_service.create_mission(
            MissionCreateRequest(
                title="B Mission",
                objective="B Mission",
                auto_start=False,
                steps=[
                    MissionPlanStep(
                        step_number=1,
                        title="B S1",
                        description="B S1",
                        tool_name="create_task",
                        inputs={"title": "B"},
                        depends_on=[],
                        requires_approval=True,
                    )
                ],
            ),
            user_id=self.user_b_id,
        )

        # Mix-and-match: User B's parent ID + User A's child step ID must fail with 404
        self.assertEqual(
            self.client_b.patch(
                f"/api/goals/{g_b.id}/steps/{g_a.steps[0].id}",
                json={"status": "completed"},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client_b.post(
                f"/api/goals/{g_b.id}/steps/{g_a.steps[0].id}/execute",
                json={"approved": True},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client_b.post(
                f"/api/workflows/{wf_b.id}/steps/{wf_a.steps[0].id}/approve",
                json={"approved": True},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client_b.post(
                f"/api/workflows/{wf_b.id}/steps/{wf_a.steps[0].id}/retry",
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client_b.patch(
                f"/api/missions/{m_b.id}/steps/{m_a.steps[0].id}",
                json={"title": "Hijacked"},
            ).status_code,
            404,
        )
        # Start m_b so it is active/awaiting_approval and reaches step-ID resolution
        mission_service.start_mission(m_b.id, user_id=self.user_b_id)
        self.assertEqual(
            self.client_b.post(
                f"/api/missions/{m_b.id}/steps/{m_a.steps[0].id}/approve",
                json={"approved": True},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client_b.post(
                f"/api/missions/{m_b.id}/steps/{m_a.steps[0].id}/retry",
            ).status_code,
            404,
        )

        # User B trying to link User A's task or workflow into User B's goal must fail
        t_a = task_service.create_task(TaskCreate(title="A private task"), user_id=self.user_a_id)
        self.assertIn(
            self.client_b.post(
                "/api/goals",
                json={
                    "title": "Hijack link goal",
                    "steps": [{"title": "S1", "linked_task_id": t_a.id}],
                },
            ).status_code,
            (404, 422),
        )
        self.assertIn(
            self.client_b.patch(
                f"/api/goals/{g_b.id}/steps/{g_b.steps[0].id}",
                json={"linked_workflow_id": wf_a.id},
            ).status_code,
            (404, 422),
        )

    def test_cross_tenant_execution_id_hijack_preserves_user_a_receipt(self) -> None:
        with patch.object(
            main,
            "generate_document_draft",
            return_value=DocumentGenerateResponse(
                title="A Doc", content="A Content", document_type="note"
            ),
        ):
            doc_gen = self.client_a.post(
                "/api/documents/generate", json={"instruction": "Write A doc"}
            )
        doc_exec_id = doc_gen.json()["receipt"]["execution_id"]

        with patch.object(
            main,
            "generate_email_draft",
            return_value=EmailGenerateResponse(subject="A Sub", body="A Body"),
        ):
            email_gen = self.client_a.post(
                "/api/emails/generate",
                json={"recipient": "a@example.com", "purpose": "A purpose"},
            )
        email_exec_id = email_gen.json()["execution_id"]

        # User B cannot hijack either pending execution_id
        self.assertEqual(
            self.client_b.post(
                "/api/documents/execute",
                json={
                    "execution_id": doc_exec_id,
                    "approved": True,
                    "title": "Stolen",
                    "content": "Stolen",
                    "document_type": "note",
                },
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client_b.post(
                "/api/emails",
                json={
                    "recipient": "b@example.com",
                    "subject": "Stolen",
                    "body": "Stolen",
                    "execution_id": email_exec_id,
                },
            ).status_code,
            404,
        )

        # User A's receipts remain pending and intact
        doc_receipts = self.client_a.get("/api/documents/receipts").json()
        self.assertEqual(doc_receipts[0]["save_status"], "pending")
        email_receipts = self.client_a.get("/api/emails/receipts").json()
        self.assertEqual(email_receipts[0]["save_status"], "pending")

    def test_cross_tenant_memory_capture_and_calendar_exclude_id(self) -> None:
        mem_a = memory_service.create_memory(
            MemoryCreate(memory_type="project", content="ALICE_SECRET_PROJECT_XYZ"),
            user_id=self.user_a_id,
        )
        # User B trying conversational forget/update cannot touch Alice's memory
        forget_b = self.client_b.post(
            "/api/memories/capture",
            json={"instruction": "Forget ALICE_SECRET_PROJECT_XYZ"},
        )
        self.assertEqual(forget_b.status_code, 200)
        self.assertEqual(forget_b.json()["action"], "clarify")
        self.assertIsNotNone(memory_service.get_memory(mem_a.id, user_id=self.user_a_id))

        # User B passing User A's calendar event ID in exclude_event_id gets no conflict leak
        ev_a = calendar_service.create_event(
            CalendarEventCreate(
                title="Alice Private Event",
                start_datetime="2026-12-28T10:00:00+00:00",
                end_datetime="2026-12-28T11:00:00+00:00",
            ),
            user_id=self.user_a_id,
        )
        chk_b = self.client_b.post(
            "/api/calendar/conflicts/check",
            json={
                "start_datetime": "2026-12-28T10:00:00+00:00",
                "end_datetime": "2026-12-28T11:00:00+00:00",
                "exclude_event_id": ev_a.id,
            },
        )
        self.assertEqual(chk_b.status_code, 200)
        self.assertFalse(chk_b.json()["has_conflict"])
        self.assertEqual(chk_b.json()["conflicts"], [])


if __name__ == "__main__":
    unittest.main()
