import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.tests.auth_test_helper import authenticate_client

from backend.app import db, main
from backend.app.schemas import (
    DocumentGenerateResponse,
    EmailGenerateResponse,
    ResearchSource,
    ResearchSynthesis,
    WorkflowPlanResponse,
)
from backend.app.services import research_service, sarvam_service


class WorkflowRecoveryAndApiTests(unittest.TestCase):
    """Tests for Step 17.1B planning endpoint, failed-step retry, and crash recovery."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmpdir.name) / "test_recovery.db"
        db.init_db()
        self.client = authenticate_client(TestClient(main.app))

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmpdir.cleanup()

    def test_separate_planning_endpoint_does_not_persist_or_execute(self) -> None:
        plan = WorkflowPlanResponse.model_validate(
            {
                "goal": "Research FastAPI and create a note",
                "steps": [
                    {
                        "step_number": 1,
                        "tool_name": "web_research",
                        "description": "Research FastAPI",
                        "inputs": {"query": "FastAPI", "max_results": 3},
                        "depends_on": [],
                        "requires_approval": False,
                    },
                    {
                        "step_number": 2,
                        "tool_name": "create_document",
                        "description": "Create note",
                        "inputs": {"instruction": "Summarize FastAPI", "document_type": "note"},
                        "depends_on": [1],
                        "requires_approval": True,
                    },
                ],
            }
        )
        with patch.object(sarvam_service, "generate_workflow_plan", return_value=plan):
            resp = self.client.post(
                "/api/agent/workflows/plan",
                json={"instruction": "Research FastAPI and create a note"},
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["goal"], "Research FastAPI and create a note")
        self.assertEqual(len(resp.json()["steps"]), 2)
        # Zero DB records created and zero tools executed
        self.assertEqual(self.client.get("/api/workflows").json(), [])
        self.assertEqual(self.client.get("/api/research/history").json(), [])
        self.assertEqual(self.client.get("/api/documents").json(), [])

        # Clarification returned cleanly without DB writes
        clarify = WorkflowPlanResponse(
            needs_clarification=True,
            clarification_question="Which recipient email should I use?",
            goal="Draft email",
            steps=[],
        )
        with patch.object(sarvam_service, "generate_workflow_plan", return_value=clarify):
            resp2 = self.client.post(
                "/api/agent/workflows/plan",
                json={"instruction": "Email my team"},
            )
        self.assertEqual(resp2.status_code, 200)
        self.assertTrue(resp2.json()["needs_clarification"])
        self.assertEqual(self.client.get("/api/workflows").json(), [])

    def test_interrupted_research_step_recovers_and_completes(self) -> None:
        plan = WorkflowPlanResponse.model_validate(
            {
                "goal": "Research SQLite",
                "steps": [
                    {
                        "step_number": 1,
                        "tool_name": "web_research",
                        "description": "Search SQLite WAL",
                        "inputs": {"query": "SQLite WAL", "max_results": 2},
                        "depends_on": [],
                        "requires_approval": False,
                    }
                ],
            }
        )
        with patch.object(sarvam_service, "generate_workflow_plan", return_value=plan):
            wf = self.client.post(
                "/api/workflows",
                json={"instruction": "Research SQLite", "auto_run": False},
            ).json()
        wf_id = wf["id"]
        step_id = wf["steps"][0]["id"]

        # Simulate crash while idempotent web_research step was 'running'
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE agent_workflow_steps SET status = 'running' WHERE id = ?",
                (step_id,),
            )

        fake_sources = [
            ResearchSource(
                title="WAL",
                url="https://www.sqlite.org/wal.html",
                snippet="WAL mode",
                domain="www.sqlite.org",
                published_date=None,
            )
        ]
        fake_synth = ResearchSynthesis(
            summary="WAL improves concurrency.",
            findings=[],
            conflicts=None,
            conclusion="Use WAL.",
        )
        with (
            patch.object(research_service, "get_search_provider") as mock_prov,
            patch.object(research_service, "synthesize_research", return_value=fake_synth),
        ):
            mock_prov.return_value.search.return_value = fake_sources
            resumed = self.client.post(f"/api/workflows/{wf_id}/run")

        self.assertEqual(resumed.status_code, 200)
        data = resumed.json()
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["steps"][0]["status"], "completed")
        self.assertEqual(data["steps"][0]["retry_count"], 1)

    def test_interrupted_document_step_prevents_duplicate_writes_and_blocks_retry(self) -> None:
        plan = WorkflowPlanResponse.model_validate(
            {
                "goal": "Create document",
                "steps": [
                    {
                        "step_number": 1,
                        "tool_name": "create_document",
                        "description": "Create doc",
                        "inputs": {
                            "title": "Design Doc",
                            "content": "Content",
                            "document_type": "document",
                        },
                        "depends_on": [],
                        "requires_approval": True,
                    }
                ],
            }
        )
        with patch.object(sarvam_service, "generate_workflow_plan", return_value=plan):
            wf = self.client.post(
                "/api/workflows",
                json={"instruction": "Create doc", "auto_run": False},
            ).json()
        wf_id = wf["id"]
        step_id = wf["steps"][0]["id"]

        # Simulate: document was already written to DB right before crash marked step 'completed'
        self.client.post(
            "/api/documents",
            json={"title": "Design Doc", "content": "Content", "document_type": "document"},
        )
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE agent_workflow_steps SET status = 'running' WHERE id = ?",
                (step_id,),
            )

        resumed = self.client.post(f"/api/workflows/{wf_id}/run")
        self.assertEqual(resumed.status_code, 200)
        self.assertEqual(resumed.json()["status"], "failed")
        self.assertEqual(resumed.json()["steps"][0]["status"], "failed")
        # Attempting automatic retry on interrupted non-idempotent step must be refused (409)
        r_retry = self.client.post(f"/api/workflows/{wf_id}/steps/{step_id}/retry")
        self.assertEqual(r_retry.status_code, 409)
        # Still only 1 document in DB (no duplicate created)
        self.assertEqual(len(self.client.get("/api/documents").json()), 1)

    def test_failed_step_retry_bounded_and_preserves_completed_dependency(self) -> None:
        plan = WorkflowPlanResponse.model_validate(
            {
                "goal": "Research then draft email",
                "steps": [
                    {
                        "step_number": 1,
                        "tool_name": "web_research",
                        "description": "Research topic",
                        "inputs": {"query": "SQLite", "max_results": 1},
                        "depends_on": [],
                        "requires_approval": False,
                    },
                    {
                        "step_number": 2,
                        "tool_name": "draft_email",
                        "description": "Draft email",
                        "inputs": {
                            "recipient": "team@example.com",
                            "purpose": "Share findings",
                            "use_prior_research": True,
                        },
                        "depends_on": [1],
                        "requires_approval": True,
                    },
                ],
            }
        )
        fake_sources = [
            ResearchSource(
                title="SQLite",
                url="https://sqlite.org/",
                snippet="SQLite DB",
                domain="sqlite.org",
                published_date=None,
            )
        ]
        fake_synth = ResearchSynthesis(
            summary="SQLite summary.", findings=[], conflicts=None, conclusion="Done."
        )
        fake_email = EmailGenerateResponse(subject="SQLite", body="Summary body")

        with (
            patch.object(sarvam_service, "generate_workflow_plan", return_value=plan),
            patch.object(research_service, "get_search_provider") as mock_prov,
            patch.object(research_service, "synthesize_research", return_value=fake_synth),
        ):
            mock_prov.return_value.search.return_value = fake_sources
            wf = self.client.post(
                "/api/workflows",
                json={"instruction": "Research then draft email"},
            ).json()

        wf_id = wf["id"]
        step1_id = wf["steps"][0]["id"]
        step2_id = wf["steps"][1]["id"]
        orig_idem_key = wf["steps"][1]["idempotency_key"]

        # Retrying a completed step is rejected (409)
        self.assertEqual(
            self.client.post(f"/api/workflows/{wf_id}/steps/{step1_id}/retry").status_code,
            409,
        )

        # Approve step 2, but simulate Sarvam failure during draft_email
        with patch.object(
            sarvam_service,
            "generate_email_draft",
            side_effect=sarvam_service.SarvamUpstreamError("Upstream timeout"),
        ):
            fail_resp = self.client.post(
                f"/api/workflows/{wf_id}/steps/{step2_id}/approve",
                json={"approved": True},
            ).json()

        self.assertEqual(fail_resp["status"], "partially_completed")
        self.assertEqual(fail_resp["steps"][0]["status"], "completed")
        self.assertEqual(fail_resp["steps"][1]["status"], "failed")
        self.assertEqual(fail_resp["steps"][1]["retry_count"], 1)

        # Retry step 2 now succeeds; step 1 is NOT re-executed, idempotency_key preserved
        with (
            patch.object(research_service, "get_search_provider") as mock_prov_retry,
            patch.object(sarvam_service, "generate_email_draft", return_value=fake_email) as mock_em,
        ):
            retried = self.client.post(
                f"/api/workflows/{wf_id}/steps/{step2_id}/retry"
            )
            self.assertEqual(retried.status_code, 200)
            data = retried.json()
            self.assertEqual(data["status"], "completed")
            self.assertEqual(data["steps"][1]["status"], "completed")
            self.assertEqual(data["steps"][1]["idempotency_key"], orig_idem_key)
            self.assertEqual(mock_prov_retry.return_value.search.call_count, 0)
            self.assertEqual(mock_em.call_count, 1)

        # Repeated retry on completed step -> 409, still only 1 email draft
        self.assertEqual(
            self.client.post(f"/api/workflows/{wf_id}/steps/{step2_id}/retry").status_code,
            409,
        )
        self.assertEqual(len(self.client.get("/api/emails").json()), 1)

    def test_calendar_event_no_duplicates_and_cancel_preserves_completed_work(self) -> None:
        plan = WorkflowPlanResponse.model_validate(
            {
                "goal": "Create task and calendar event",
                "steps": [
                    {
                        "step_number": 1,
                        "tool_name": "create_task",
                        "description": "Create task",
                        "inputs": {"title": "Prep slides", "priority": "high"},
                        "depends_on": [],
                        "requires_approval": True,
                    },
                    {
                        "step_number": 2,
                        "tool_name": "manage_calendar",
                        "description": "Create meeting",
                        "inputs": {
                            "action": "create_event",
                            "title": "Demo Review",
                            "start_datetime": "2026-12-26T10:00:00+05:30",
                            "end_datetime": "2026-12-26T10:30:00+05:30",
                        },
                        "depends_on": [1],
                        "requires_approval": True,
                    },
                ],
            }
        )
        with patch.object(sarvam_service, "generate_workflow_plan", return_value=plan):
            wf = self.client.post(
                "/api/workflows", json={"instruction": "Create task and event"}
            ).json()
        wf_id = wf["id"]
        step1_id = wf["steps"][0]["id"]
        step2_id = wf["steps"][1]["id"]

        # Approve step 1 -> completes task, pauses at step 2
        self.client.post(
            f"/api/workflows/{wf_id}/steps/{step1_id}/approve",
            json={"approved": True},
        )
        # Cancel workflow before step 2 -> step 1 task remains in DB, step 2 skipped
        cancelled = self.client.post(f"/api/workflows/{wf_id}/cancel").json()
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(cancelled["steps"][0]["status"], "completed")
        self.assertEqual(cancelled["steps"][1]["status"], "skipped")
        self.assertEqual(len(self.client.get("/api/tasks").json()), 1)
        self.assertEqual(len(self.client.get("/api/calendar/events").json()), 0)

        # Approving step 2 on a cancelled workflow is rejected (409)
        self.assertEqual(
            self.client.post(
                f"/api/workflows/{wf_id}/steps/{step2_id}/approve",
                json={"approved": True},
            ).status_code,
            409,
        )


if __name__ == "__main__":
    unittest.main()
