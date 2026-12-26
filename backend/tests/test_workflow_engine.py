import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from backend.tests.auth_test_helper import authenticate_client
from pydantic import ValidationError

from backend.app import db, main
from backend.app.schemas import (
    DocumentGenerateResponse,
    EmailGenerateResponse,
    ResearchSource,
    ResearchSynthesis,
    WorkflowPlanResponse,
)
from backend.app.services import research_service, sarvam_service, workflow_service
from backend.app.services.tool_registry import TOOL_REGISTRY, ToolNotRegisteredError


class WorkflowEngineTests(unittest.TestCase):
    """Tests for Step 17.1 Unified AI Execution Engine & Workflow Foundation."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmpdir.name) / "test_workflows.db"
        db.init_db()
        self.client = authenticate_client(TestClient(main.app))

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmpdir.cleanup()

    def test_tool_registry_excludes_unimplemented_tools(self) -> None:
        self.assertIn("web_research", TOOL_REGISTRY)
        self.assertIn("create_task", TOOL_REGISTRY)
        self.assertIn("create_document", TOOL_REGISTRY)
        self.assertIn("draft_email", TOOL_REGISTRY)
        self.assertIn("manage_calendar", TOOL_REGISTRY)
        self.assertIn("create_reminder", TOOL_REGISTRY)
        self.assertNotIn("send_email", TOOL_REGISTRY)

    def test_planner_rejects_unregistered_tools_and_bad_dependencies(self) -> None:
        with self.assertRaises(ValidationError):
            WorkflowPlanResponse.model_validate(
                {
                    "goal": "Send email",
                    "steps": [
                        {
                            "step_number": 1,
                            "tool_name": "send_email",
                            "description": "Send email directly",
                            "inputs": {},
                            "depends_on": [],
                            "requires_approval": True,
                        }
                    ],
                }
            )

        with self.assertRaises(ValidationError):
            WorkflowPlanResponse.model_validate(
                {
                    "goal": "Invalid deps",
                    "steps": [
                        {
                            "step_number": 1,
                            "tool_name": "web_research",
                            "description": "Research",
                            "inputs": {"query": "FastAPI"},
                            "depends_on": [2],
                            "requires_approval": False,
                        }
                    ],
                }
            )

        # Consequential tools cannot have requires_approval downgraded to False.
        plan = WorkflowPlanResponse.model_validate(
            {
                "goal": "Draft email",
                "steps": [
                    {
                        "step_number": 1,
                        "tool_name": "draft_email",
                        "description": "Draft email",
                        "inputs": {"recipient": "a@b.com", "purpose": "Update"},
                        "depends_on": [],
                        "requires_approval": False,
                    }
                ],
            }
        )
        self.assertTrue(plan.steps[0].requires_approval)

        # generate_workflow_plan must wrap ValidationError into SarvamUpstreamError (not leak raw Pydantic 422)
        with patch.object(
            sarvam_service, "_call_sarvam_json", return_value={"instruction": "bad shape"}
        ):
            with self.assertRaises(sarvam_service.SarvamUpstreamError) as ctx:
                sarvam_service.generate_workflow_plan("Create a document")
        self.assertEqual(str(ctx.exception), sarvam_service.PLANNER_USER_ERROR)

    def test_clarification_workflow_persists_without_executing_steps(self) -> None:
        clarify_plan = WorkflowPlanResponse(
            needs_clarification=True,
            clarification_question="Which team email address should I draft to?",
            goal="Draft email to team",
            steps=[],
        )
        with patch.object(
            sarvam_service, "generate_workflow_plan", return_value=clarify_plan
        ):
            resp = self.client.post(
                "/api/workflows",
                json={"instruction": "Email my team about the release"},
            )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertEqual(data["status"], "pending")
        self.assertEqual(
            data["clarification_question"],
            "Which team email address should I draft to?",
        )
        self.assertEqual(data["steps"], [])

    def test_sequential_execution_pauses_at_approval_and_is_idempotent(self) -> None:
        plan = WorkflowPlanResponse.model_validate(
            {
                "goal": "Research FastAPI, create a note, and draft an email",
                "steps": [
                    {
                        "step_number": 1,
                        "tool_name": "web_research",
                        "description": "Research FastAPI",
                        "inputs": {"query": "FastAPI", "max_results": 2},
                        "depends_on": [],
                        "requires_approval": False,
                    },
                    {
                        "step_number": 2,
                        "tool_name": "create_document",
                        "description": "Create note from findings",
                        "inputs": {
                            "instruction": "Summarize FastAPI",
                            "document_type": "note",
                            "use_prior_research": True,
                        },
                        "depends_on": [1],
                        "requires_approval": True,
                    },
                    {
                        "step_number": 3,
                        "tool_name": "draft_email",
                        "description": "Draft team email",
                        "inputs": {
                            "recipient": "team@example.com",
                            "purpose": "Share FastAPI summary",
                            "use_prior_research": True,
                        },
                        "depends_on": [2],
                        "requires_approval": True,
                    },
                ],
            }
        )

        fake_sources = [
            ResearchSource(
                title="FastAPI",
                url="https://fastapi.tiangolo.com/",
                snippet="Modern Python web framework",
                domain="fastapi.tiangolo.com",
                published_date=None,
            )
        ]
        fake_synth = ResearchSynthesis(
            summary="FastAPI is a fast Python framework.",
            findings=[],
            conflicts=None,
            conclusion="Great for APIs.",
        )
        fake_doc = DocumentGenerateResponse(
            title="FastAPI Note", content="Summary content", document_type="note"
        )
        fake_email = EmailGenerateResponse(
            subject="FastAPI Summary", body="Team,\n\nSee FastAPI summary."
        )

        with (
            patch.object(sarvam_service, "generate_workflow_plan", return_value=plan),
            patch.object(research_service, "get_search_provider") as mock_prov,
            patch.object(
                research_service, "synthesize_research", return_value=fake_synth
            ),
            patch.object(
                sarvam_service, "generate_document_draft", return_value=fake_doc
            ) as mock_doc_gen,
            patch.object(
                sarvam_service, "generate_email_draft", return_value=fake_email
            ) as mock_email_gen,
        ):
            mock_prov.return_value.search.return_value = fake_sources

            # 1. Create workflow -> executes step 1 (web_research) and pauses at step 2
            r_create = self.client.post(
                "/api/workflows",
                json={"instruction": "Research FastAPI, create note, draft email"},
            )
            self.assertEqual(r_create.status_code, 201)
            wf = r_create.json()
            wf_id = wf["id"]
            self.assertEqual(wf["status"], "awaiting_approval")
            self.assertEqual(wf["steps"][0]["status"], "completed")
            self.assertEqual(wf["steps"][1]["status"], "awaiting_approval")
            self.assertEqual(wf["steps"][2]["status"], "pending")
            self.assertEqual(mock_doc_gen.call_count, 0)

            # 2. Approve step 2 -> executes step 2 and pauses at step 3
            step2_id = wf["steps"][1]["id"]
            r_app2 = self.client.post(
                f"/api/workflows/{wf_id}/steps/{step2_id}/approve",
                json={"approved": True},
            )
            self.assertEqual(r_app2.status_code, 200)
            wf2 = r_app2.json()
            self.assertEqual(wf2["status"], "awaiting_approval")
            self.assertEqual(wf2["steps"][1]["status"], "completed")
            self.assertEqual(wf2["steps"][2]["status"], "awaiting_approval")
            self.assertEqual(mock_doc_gen.call_count, 1)

            # Idempotency: re-approving step 2 must NOT re-execute it
            r_app2_dup = self.client.post(
                f"/api/workflows/{wf_id}/steps/{step2_id}/approve",
                json={"approved": True},
            )
            self.assertEqual(r_app2_dup.status_code, 200)
            self.assertEqual(mock_doc_gen.call_count, 1)

            # 3. Approve step 3 -> completes workflow
            step3_id = wf2["steps"][2]["id"]
            r_app3 = self.client.post(
                f"/api/workflows/{wf_id}/steps/{step3_id}/approve",
                json={"approved": True},
            )
            self.assertEqual(r_app3.status_code, 200)
            wf3 = r_app3.json()
            self.assertEqual(wf3["status"], "completed")
            self.assertEqual(wf3["steps"][2]["status"], "completed")
            self.assertEqual(wf3["steps"][2]["output_data"]["status"], "draft")
            self.assertIn("Completed: 3/3 steps", wf3["final_report"])
            self.assertEqual(mock_email_gen.call_count, 1)

            # Re-running completed workflow is a no-op
            r_rerun = self.client.post(f"/api/workflows/{wf_id}/run")
            self.assertEqual(r_rerun.status_code, 200)
            self.assertEqual(mock_prov.return_value.search.call_count, 1)
            self.assertEqual(mock_doc_gen.call_count, 1)
            self.assertEqual(mock_email_gen.call_count, 1)

    def test_failure_skips_dependents_and_crash_recovery_prevents_dup_writes(self) -> None:
        plan = WorkflowPlanResponse.model_validate(
            {
                "goal": "Create task then document",
                "steps": [
                    {
                        "step_number": 1,
                        "tool_name": "create_task",
                        "description": "Create task",
                        "inputs": {"title": "Task 1", "priority": "normal"},
                        "depends_on": [],
                        "requires_approval": True,
                    },
                    {
                        "step_number": 2,
                        "tool_name": "create_document",
                        "description": "Create doc",
                        "inputs": {
                            "title": "Doc 1",
                            "content": "Body",
                            "document_type": "note",
                        },
                        "depends_on": [1],
                        "requires_approval": True,
                    },
                ],
            }
        )
        with patch.object(sarvam_service, "generate_workflow_plan", return_value=plan):
            r_create = self.client.post(
                "/api/workflows",
                json={"instruction": "Create task then doc", "auto_run": False},
            )
        wf_id = r_create.json()["id"]
        step1_id = r_create.json()["steps"][0]["id"]

        # Simulate crash while step 1 was 'running' (non-idempotent side-effecting tool)
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE agent_workflow_steps SET status = 'running' WHERE id = ?",
                (step1_id,),
            )

        r_resume = self.client.post(f"/api/workflows/{wf_id}/run")
        self.assertEqual(r_resume.status_code, 200)
        wf = r_resume.json()
        self.assertEqual(wf["status"], "failed")
        self.assertEqual(wf["steps"][0]["status"], "failed")
        self.assertIn("interrupted", wf["steps"][0]["error_message"].lower())
        self.assertEqual(wf["steps"][1]["status"], "skipped")
        self.assertEqual(self.client.get("/api/tasks").json(), [])

        # Integrity check on test DB
        with sqlite3.connect(db.DB_PATH) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check;").fetchall(), [("ok",)])
            self.assertEqual(conn.execute("PRAGMA foreign_key_check;").fetchall(), [])

    def test_cancel_workflow_skips_remaining_steps(self) -> None:
        plan = WorkflowPlanResponse.model_validate(
            {
                "goal": "Create task",
                "steps": [
                    {
                        "step_number": 1,
                        "tool_name": "create_task",
                        "description": "Create task",
                        "inputs": {"title": "Task A", "priority": "normal"},
                        "depends_on": [],
                        "requires_approval": True,
                    }
                ],
            }
        )
        with patch.object(sarvam_service, "generate_workflow_plan", return_value=plan):
            wf_id = self.client.post(
                "/api/workflows",
                json={"instruction": "Create task"},
            ).json()["id"]

        r_cancel = self.client.post(f"/api/workflows/{wf_id}/cancel")
        self.assertEqual(r_cancel.status_code, 200)
        self.assertEqual(r_cancel.json()["status"], "cancelled")
        self.assertEqual(r_cancel.json()["steps"][0]["status"], "skipped")
        self.assertEqual(self.client.post("/api/workflows/999999/cancel").status_code, 404)

    def test_workflow_planner_reliability_and_validation_contracts(self) -> None:
        valid_payload = {
            "needs_clarification": False,
            "clarification_question": None,
            "detected_language": "en-IN",
            "goal": "Create checklist task",
            "steps": [
                {
                    "step_number": 1,
                    "tool_name": "create_task",
                    "description": "Create checklist task",
                    "inputs": {"title": "Prepare FastAPI slides", "priority": "normal"},
                    "depends_on": [],
                    "requires_approval": True,
                }
            ],
        }

        # 1. Valid response succeeds on first attempt without json_object response_format
        with patch.object(
            sarvam_service, "_call_sarvam_json", return_value=valid_payload
        ) as mock_call:
            plan = sarvam_service.generate_workflow_plan("Create checklist task")
        self.assertEqual(plan.goal, "Create checklist task")
        self.assertEqual(mock_call.call_count, 1)
        self.assertFalse(mock_call.call_args.kwargs.get("use_json_response_format", True))

        # 2. Unexpected wrapper {"workflow": ...} is safely unwrapped
        with patch.object(
            sarvam_service, "_call_sarvam_json", return_value={"workflow": valid_payload}
        ):
            wrapped_plan = sarvam_service.generate_workflow_plan("Create checklist task")
        self.assertEqual(wrapped_plan.goal, "Create checklist task")

        # 3. Missing mandatory fields retries up to PLANNER_MAX_ATTEMPTS then raises safe error
        with patch.object(
            sarvam_service, "_call_sarvam_json", return_value={"steps": []}
        ) as mock_missing:
            with self.assertRaises(sarvam_service.SarvamUpstreamError) as ctx:
                sarvam_service.generate_workflow_plan("Create checklist task")
        self.assertEqual(str(ctx.exception), sarvam_service.PLANNER_USER_ERROR)
        self.assertEqual(mock_missing.call_count, sarvam_service.PLANNER_MAX_ATTEMPTS)

        # 4. Unknown tool is rejected
        bad_tool = {
            "goal": "Send email",
            "steps": [
                {
                    "step_number": 1,
                    "tool_name": "send_email",
                    "description": "Send email",
                    "inputs": {},
                    "depends_on": [],
                    "requires_approval": True,
                }
            ],
        }
        with patch.object(sarvam_service, "_call_sarvam_json", return_value=bad_tool):
            with self.assertRaises(sarvam_service.SarvamUpstreamError):
                sarvam_service.generate_workflow_plan("Send email")

        # 5. Invalid dependencies are rejected
        bad_deps = {
            "goal": "Bad deps",
            "steps": [
                {
                    "step_number": 1,
                    "tool_name": "create_task",
                    "description": "Task",
                    "inputs": {"title": "A"},
                    "depends_on": [2],
                    "requires_approval": True,
                }
            ],
        }
        with patch.object(sarvam_service, "_call_sarvam_json", return_value=bad_deps):
            with self.assertRaises(sarvam_service.SarvamUpstreamError):
                sarvam_service.generate_workflow_plan("Create task")

        # 6. Recoverable malformed response followed by valid retry succeeds
        with patch.object(
            sarvam_service,
            "_call_sarvam_json",
            side_effect=[{"instruction": "bad shape"}, valid_payload],
        ) as mock_recover:
            recovered = sarvam_service.generate_workflow_plan("Create checklist task")
        self.assertEqual(recovered.goal, "Create checklist task")
        self.assertEqual(mock_recover.call_count, 2)

        # 7. Non-retryable failure is NOT retried
        with patch.object(
            sarvam_service,
            "_call_sarvam_json",
            side_effect=sarvam_service._NonRetryableSarvamError("401 unauthorized"),
        ) as mock_nonretry:
            with self.assertRaises(sarvam_service.SarvamUpstreamError):
                sarvam_service.generate_workflow_plan("Create checklist task")
        self.assertEqual(mock_nonretry.call_count, 1)

        # 8. Invalid JSON from underlying client triggers retry and safe error
        fake_msg = type("Msg", (), {"content": "{not valid json"})()
        fake_choice = type("Choice", (), {"message": fake_msg})()
        fake_resp = type("Resp", (), {"choices": [fake_choice]})()
        fake_client = type(
            "Client",
            (),
            {"chat": type("Chat", (), {"completions": lambda *a, **kw: fake_resp})()},
        )()
        with patch.object(sarvam_service, "get_sarvam_client", return_value=fake_client):
            with self.assertRaises(sarvam_service.SarvamUpstreamError) as json_ctx:
                sarvam_service.generate_workflow_plan("Create checklist task")
        self.assertEqual(str(json_ctx.exception), sarvam_service.PLANNER_USER_ERROR)

    def test_goal_step_execution_approval_and_failure_paths(self) -> None:
        # Create a goal directly
        r_goal = self.client.post(
            "/api/goals",
            json={
                "title": "Demo Prep",
                "description": "Prepare demo",
                "steps": [
                    {
                        "title": "Create demo checklist task",
                        "description": "Create a task to prepare FastAPI demo slides",
                        "suggested_tool": "create_task",
                    }
                ],
            },
        )
        self.assertEqual(r_goal.status_code, 201)
        goal = r_goal.json()
        goal_id = goal["id"]
        step_id = goal["steps"][0]["id"]

        # Failure path: Sarvam returns invalid shape -> HTTP 502, step remains pending (no false completion)
        with patch.object(
            sarvam_service, "_call_sarvam_json", return_value={"instruction": "bad shape"}
        ):
            r_fail = self.client.post(
                f"/api/goals/{goal_id}/steps/{step_id}/execute",
                json={"approved": True},
            )
        self.assertEqual(r_fail.status_code, 502)
        goal_after_fail = self.client.get(f"/api/goals/{goal_id}").json()
        self.assertEqual(goal_after_fail["steps"][0]["status"], "pending")
        self.assertIsNone(goal_after_fail["steps"][0]["linked_workflow_id"])

        # Success path: valid plan -> awaiting_approval -> explicit approve -> task created & step completed
        valid_plan = {
            "needs_clarification": False,
            "clarification_question": None,
            "detected_language": "en-IN",
            "goal": "Create demo checklist task",
            "steps": [
                {
                    "step_number": 1,
                    "tool_name": "create_task",
                    "description": "Create a task to prepare FastAPI demo slides",
                    "inputs": {"title": "Prepare FastAPI demo slides", "priority": "normal"},
                    "depends_on": [],
                    "requires_approval": True,
                }
            ],
        }
        with patch.object(sarvam_service, "_call_sarvam_json", return_value=valid_plan):
            r_exec = self.client.post(
                f"/api/goals/{goal_id}/steps/{step_id}/execute",
                json={"approved": True},
            )
        self.assertEqual(r_exec.status_code, 200)
        goal_in_prog = r_exec.json()
        self.assertEqual(goal_in_prog["steps"][0]["status"], "in_progress")
        wf_id = goal_in_prog["steps"][0]["linked_workflow_id"]
        self.assertIsNotNone(wf_id)

        wf = self.client.get(f"/api/workflows/{wf_id}").json()
        self.assertEqual(wf["status"], "awaiting_approval")
        wf_step_id = wf["steps"][0]["id"]

        r_approve = self.client.post(
            f"/api/workflows/{wf_id}/steps/{wf_step_id}/approve",
            json={"approved": True},
        )
        self.assertEqual(r_approve.status_code, 200)
        self.assertEqual(r_approve.json()["status"], "completed")

        tasks = self.client.get("/api/tasks").json()
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["title"], "Prepare FastAPI demo slides")

        goal_after_approve = self.client.get(f"/api/goals/{goal_id}").json()
        self.assertEqual(goal_after_approve["steps"][0]["status"], "completed")
        self.assertEqual(goal_after_approve["steps"][0]["linked_workflow_id"], wf_id)

    def test_workflow_planner_receives_workspace_context_and_conversation_history(self) -> None:
        # Seed a pending task, upcoming calendar event, and active goal
        self.client.post("/api/tasks", json={"title": "Review architecture", "priority": "high"})
        self.client.post(
            "/api/calendar/events",
            json={
                "title": "Design Sync",
                "start_datetime": "2027-01-10T10:00:00+05:30",
                "end_datetime": "2027-01-10T11:00:00+05:30",
                "timezone": "Asia/Kolkata",
            },
        )
        self.client.post(
            "/api/goals",
            json={
                "title": "Ship v1",
                "steps": [{"title": "Finalize docs"}],
            },
        )

        mock_plan = WorkflowPlanResponse.model_validate(
            {
                "goal": "Prepare notes for Design Sync",
                "steps": [
                    {
                        "step_number": 1,
                        "tool_name": "create_document",
                        "description": "Draft notes for Design Sync",
                        "inputs": {"title": "Design Sync Notes", "content": "Agenda", "document_type": "note"},
                        "depends_on": [],
                        "requires_approval": True,
                    }
                ],
            }
        )
        with patch.object(
            sarvam_service, "generate_workflow_plan", return_value=mock_plan
        ) as mock_gen:
            resp = self.client.post(
                "/api/agent/workflows/plan",
                json={
                    "instruction": "Prepare notes for my next meeting",
                    "local_now": "2027-01-10T08:00:00+05:30",
                    "conversation_history": [
                        {"role": "user", "content": "What is on my schedule?"},
                        {"role": "assistant", "content": "You have Design Sync at 10:00 AM."},
                    ],
                },
            )
        self.assertEqual(resp.status_code, 200)
        kwargs = mock_gen.call_args.kwargs
        ws_ctx = kwargs.get("workspace_context") or ""
        self.assertIn("Design Sync", ws_ctx)
        self.assertIn("Review architecture", ws_ctx)
        self.assertIn("Ship v1", ws_ctx)
        history = kwargs.get("conversation_history") or []
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["role"], "user")


if __name__ == "__main__":
    unittest.main()
