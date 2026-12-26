from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.tests.auth_test_helper import authenticate_client

from backend.app import db, main
from backend.app.schemas import WorkflowPlanResponse
from backend.app.services import sarvam_service


class AgentMemoryTests(unittest.TestCase):
    """Tests for Step 18.1 Persistent Personal Agent Memory."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmpdir.name) / "test_memories.db"
        db.init_db()
        self.client = authenticate_client(TestClient(main.app))

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmpdir.cleanup()

    def test_memory_crud_dedup_expiration_and_secret_rejection(self) -> None:
        # Reject secrets / API keys / passwords
        for bad in (
            "My Sarvam key is sk_test_1234567890abcdef",
            "password=supersecret123",
            "Authorization Bearer abcdef1234567890",
        ):
            r_bad = self.client.post(
                "/api/memories",
                json={"memory_type": "fact", "content": bad},
            )
            self.assertEqual(r_bad.status_code, 422)

        # Create & deduplicate
        r1 = self.client.post(
            "/api/memories",
            json={
                "memory_type": "project",
                "content": "My current project is ResumeMatch AI.",
                "language": "en-IN",
            },
        )
        self.assertEqual(r1.status_code, 201)
        mem_id = r1.json()["id"]

        r_dup = self.client.post(
            "/api/memories",
            json={
                "memory_type": "project",
                "content": "My current project is ResumeMatch AI.",
                "language": "en-IN",
            },
        )
        self.assertEqual(r_dup.status_code, 201)
        self.assertEqual(r_dup.json()["id"], mem_id)
        self.assertEqual(len(self.client.get("/api/memories").json()), 1)

        # Expired memory is excluded from search
        past_iso = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        self.client.post(
            "/api/memories",
            json={
                "memory_type": "fact",
                "content": "Temporary expired ResumeMatch note",
                "expires_at": past_iso,
            },
        )

        # Retrieve & update
        self.assertEqual(self.client.get(f"/api/memories/{mem_id}").status_code, 200)
        r_upd = self.client.patch(
            f"/api/memories/{mem_id}",
            json={"content": "My active project is ResumeMatch AI v2."},
        )
        self.assertEqual(r_upd.status_code, 200)
        self.assertIn("v2", r_upd.json()["content"])

        # Search returns only active non-expired match and updates last_used_at
        hits = self.client.post(
            "/api/memories/search", json={"query": "ResumeMatch", "limit": 5}
        ).json()
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["id"], mem_id)
        self.assertIsNotNone(hits[0]["last_used_at"])

        # Delete
        self.assertEqual(self.client.delete(f"/api/memories/{mem_id}").status_code, 200)
        self.assertEqual(self.client.get(f"/api/memories/{mem_id}").status_code, 404)

    def test_bounded_retrieval_and_workflow_planner_integration(self) -> None:
        # Insert 8 memories across categories
        for i in range(6):
            self.client.post(
                "/api/memories",
                json={
                    "memory_type": "preference",
                    "content": f"Formatting preference {i}: use bullet points for documents",
                },
            )
        self.client.post(
            "/api/memories",
            json={
                "memory_type": "project",
                "content": "Current project is ResumeMatch AI",
            },
        )
        self.client.post(
            "/api/memories",
            json={
                "memory_type": "communication_preference",
                "content": "Always use Marathi when I speak Marathi",
                "language": "mr-IN",
            },
        )

        # Bounded search <= 5
        hits = self.client.post(
            "/api/memories/search",
            json={"query": "Create a document for ResumeMatch AI", "limit": 5},
        ).json()
        self.assertLessEqual(len(hits), 5)
        self.assertTrue(any("ResumeMatch AI" in h["content"] for h in hits))

        # Workflow planner injects <user_memories> context without overriding instruction
        mocked_plan = WorkflowPlanResponse.model_validate(
            {
                "goal": "Create ResumeMatch AI document",
                "steps": [
                    {
                        "step_number": 1,
                        "tool_name": "create_document",
                        "description": "Create bullet-point document for ResumeMatch AI",
                        "inputs": {
                            "instruction": "Summarize ResumeMatch AI",
                            "document_type": "document",
                        },
                        "depends_on": [],
                        "requires_approval": True,
                    }
                ],
            }
        )
        with patch.object(
            sarvam_service, "generate_workflow_plan", return_value=mocked_plan
        ) as mock_plan:
            resp = self.client.post(
                "/api/agent/workflows/plan",
                json={"instruction": "Create a document for ResumeMatch AI"},
            )
        self.assertEqual(resp.status_code, 200)
        passed_ctx = mock_plan.call_args.kwargs.get("memory_context") or ""
        self.assertIn("<user_memories>", passed_ctx)
        self.assertIn("ResumeMatch AI", passed_ctx)


if __name__ == "__main__":
    unittest.main()
