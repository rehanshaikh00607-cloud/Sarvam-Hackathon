from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.tests.auth_test_helper import authenticate_client

from backend.app import db, main
from backend.app.schemas import (
    GoalBreakdownResponse,
    WorkflowPlanResponse,
)
from backend.app.services import sarvam_service


class GoalsAndFollowThroughTests(unittest.TestCase):
    """Tests for Step 18.3 Persistent Goals, Execution Engine Linking, and Follow-Through."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmpdir.name) / "test_goals.db"
        db.init_db()
        self.client = authenticate_client(TestClient(main.app))

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmpdir.cleanup()

    def test_goal_breakdown_clarification_and_completion_guard(self) -> None:
        clarify = GoalBreakdownResponse(
            needs_clarification=True,
            clarification_question="Which subject or exam date are you preparing for?",
            title="Prepare for exams",
            steps=[],
        )
        with patch.object(sarvam_service, "generate_goal_breakdown", return_value=clarify):
            r_plan = self.client.post(
                "/api/goals/plan", json={"instruction": "Help me prepare for my exams"}
            )
        self.assertEqual(r_plan.status_code, 200)
        self.assertTrue(r_plan.json()["needs_clarification"])
        self.assertEqual(self.client.get("/api/goals").json(), [])

        # Create goal with 2 steps
        r_create = self.client.post(
            "/api/goals",
            json={
                "title": "College Assignment",
                "priority": "high",
                "target_date": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(),
                "steps": [
                    {"title": "Research topic", "suggested_tool": "web_research"},
                    {"title": "Write report", "suggested_tool": "create_document"},
                ],
            },
        )
        self.assertEqual(r_create.status_code, 201)
        g = r_create.json()
        gid = g["id"]
        self.assertEqual(g["progress_percent"], 0)

        # Cannot mark goal complete while unfinished steps remain
        r_bad_done = self.client.patch(
            f"/api/goals/{gid}/status", json={"status": "completed"}
        )
        self.assertEqual(r_bad_done.status_code, 422)

        # Pause and resume goal
        self.assertEqual(
            self.client.patch(f"/api/goals/{gid}/status", json={"status": "paused"}).json()["status"],
            "paused",
        )
        self.assertEqual(
            self.client.patch(f"/api/goals/{gid}/status", json={"status": "active"}).json()["status"],
            "active",
        )

        # Complete step 1 -> 50%, still cannot complete goal
        s1, s2 = g["steps"][0]["id"], g["steps"][1]["id"]
        g1 = self.client.patch(
            f"/api/goals/{gid}/steps/{s1}", json={"status": "completed"}
        ).json()
        self.assertEqual(g1["progress_percent"], 50)
        self.assertEqual(
            self.client.patch(
                f"/api/goals/{gid}/status", json={"status": "completed"}
            ).status_code,
            422,
        )

        # Complete step 2 -> 100%, now goal can be marked completed
        g2 = self.client.patch(
            f"/api/goals/{gid}/steps/{s2}", json={"status": "completed"}
        ).json()
        self.assertEqual(g2["progress_percent"], 100)
        g_done = self.client.patch(
            f"/api/goals/{gid}/status",
            json={"status": "completed", "completion_summary": "All done!"},
        ).json()
        self.assertEqual(g_done["status"], "completed")

        # Persists across fresh client (restart simulation)
        fresh = authenticate_client(TestClient(main.app))
        self.assertEqual(fresh.get(f"/api/goals/{gid}").json()["status"], "completed")

    def test_execute_goal_step_via_workflow_engine_and_follow_through(self) -> None:
        g = self.client.post(
            "/api/goals",
            json={
                "title": "Project Launch",
                "target_date": (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat(),
                "steps": [
                    {"title": "Create launch task", "suggested_tool": "create_task"},
                    {"title": "Blocked step", "suggested_tool": "draft_email"},
                ],
            },
        ).json()
        gid = g["id"]
        s1, s2 = g["steps"][0]["id"], g["steps"][1]["id"]

        # Unapproved execution rejected
        self.assertEqual(
            self.client.post(
                f"/api/goals/{gid}/steps/{s1}/execute", json={"approved": False}
            ).status_code,
            422,
        )

        # Execute step 1 via Unified AI Execution Engine -> pauses at awaiting_approval -> step stays in_progress
        wf_plan = WorkflowPlanResponse.model_validate(
            {
                "goal": "Create launch task",
                "steps": [
                    {
                        "step_number": 1,
                        "tool_name": "create_task",
                        "description": "Create launch task",
                        "inputs": {"title": "Launch checklist", "priority": "high"},
                        "depends_on": [],
                        "requires_approval": True,
                    }
                ],
            }
        )
        with patch.object(sarvam_service, "generate_workflow_plan", return_value=wf_plan):
            exec_resp = self.client.post(
                f"/api/goals/{gid}/steps/{s1}/execute", json={"approved": True}
            )
        self.assertEqual(exec_resp.status_code, 200)
        updated_step = exec_resp.json()["steps"][0]
        self.assertEqual(updated_step["status"], "in_progress")
        self.assertIsNotNone(updated_step["linked_workflow_id"])

        # Mark step 2 blocked and check follow-through report
        self.client.patch(f"/api/goals/{gid}/steps/{s2}", json={"status": "blocked"})
        ft = self.client.get("/api/goals/follow-through").json()
        self.assertEqual(ft["active_goals"], 1)
        alert_types = {a["alert_type"] for a in ft["alerts"]}
        self.assertIn("blocked_steps", alert_types)
        self.assertIn("approaching_target", alert_types)


if __name__ == "__main__":
    unittest.main()
