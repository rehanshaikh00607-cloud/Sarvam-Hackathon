from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.tests.auth_test_helper import authenticate_client

from backend.app import db, main
from backend.app.schemas import DocumentGenerateResponse, EmailGenerateResponse


class CrudRegressionTests(unittest.TestCase):
    """Isolated CRUD, receipt, conflict, and validation tests for core modules."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmpdir.name) / "test_crud.db"
        db.init_db()
        self.client = authenticate_client(TestClient(main.app))

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmpdir.cleanup()

    def test_tasks_crud_complete_and_validation(self) -> None:
        # Create
        r_create = self.client.post(
            "/api/tasks",
            json={
                "title": "Write CRUD tests",
                "description": "Cover tasks API",
                "deadline": "2026-12-26T18:00:00+05:30",
                "priority": "high",
            },
        )
        self.assertEqual(r_create.status_code, 201)
        task_id = r_create.json()["id"]
        self.assertEqual(r_create.json()["status"], "pending")

        # List & Retrieve
        r_list = self.client.get("/api/tasks")
        self.assertEqual(r_list.status_code, 200)
        self.assertEqual(len(r_list.json()), 1)

        r_get = self.client.get(f"/api/tasks/{task_id}")
        self.assertEqual(r_get.status_code, 200)
        self.assertEqual(r_get.json()["title"], "Write CRUD tests")

        # Update
        r_patch = self.client.patch(
            f"/api/tasks/{task_id}",
            json={"title": "Write thorough CRUD tests", "priority": "normal"},
        )
        self.assertEqual(r_patch.status_code, 200)
        self.assertEqual(r_patch.json()["title"], "Write thorough CRUD tests")
        self.assertEqual(r_patch.json()["priority"], "normal")

        # Complete
        r_complete = self.client.patch(f"/api/tasks/{task_id}/complete")
        self.assertEqual(r_complete.status_code, 200)
        self.assertEqual(r_complete.json()["status"], "completed")

        # Invalid input & missing ID
        self.assertEqual(
            self.client.post("/api/tasks", json={"title": "   "}).status_code, 422
        )
        self.assertEqual(
            self.client.post(
                "/api/tasks", json={"title": "Bad", "priority": "urgent"}
            ).status_code,
            422,
        )
        self.assertEqual(self.client.get("/api/tasks/999999").status_code, 404)
        self.assertEqual(
            self.client.patch("/api/tasks/999999", json={"title": "X"}).status_code,
            404,
        )
        self.assertEqual(
            self.client.patch("/api/tasks/999999/complete").status_code, 404
        )

        # Delete
        self.assertEqual(self.client.delete(f"/api/tasks/{task_id}").status_code, 200)
        self.assertEqual(self.client.get(f"/api/tasks/{task_id}").status_code, 404)

    def test_documents_crud_generate_execute_and_receipts(self) -> None:
        mocked_draft = DocumentGenerateResponse(
            title="API Notes",
            content="## Notes\n- Keep it clean",
            document_type="note",
        )
        with patch.object(main, "generate_document_draft", return_value=mocked_draft):
            r_gen = self.client.post(
                "/api/documents/generate",
                json={"instruction": "Draft API notes"},
            )
        self.assertEqual(r_gen.status_code, 200)
        gen_data = r_gen.json()
        exec_id = gen_data["receipt"]["execution_id"]
        self.assertEqual(gen_data["receipt"]["save_status"], "pending")
        # Generation alone must not persist a document
        self.assertEqual(self.client.get("/api/documents").json(), [])

        # Unapproved execute rejected
        r_unapproved = self.client.post(
            "/api/documents/execute",
            json={
                "execution_id": exec_id,
                "approved": False,
                "title": "Unapproved",
                "content": gen_data["content"],
                "document_type": "note",
            },
        )
        self.assertEqual(r_unapproved.status_code, 422)

        # Execute save with explicit approval
        r_exec = self.client.post(
            "/api/documents/execute",
            json={
                "execution_id": exec_id,
                "approved": True,
                "title": "API Notes (Edited)",
                "content": gen_data["content"],
                "document_type": "note",
            },
        )
        self.assertEqual(r_exec.status_code, 201)
        doc_id = r_exec.json()["document"]["id"]
        self.assertEqual(r_exec.json()["receipt"]["save_status"], "saved")
        self.assertEqual(r_exec.json()["receipt"]["saved_document_id"], doc_id)

        # Duplicate execute rejected
        r_dup = self.client.post(
            "/api/documents/execute",
            json={
                "execution_id": exec_id,
                "approved": True,
                "title": "Dup",
                "content": "Dup",
                "document_type": "note",
            },
        )
        self.assertEqual(r_dup.status_code, 409)

        # List, retrieve, update, receipts, delete
        self.assertEqual(len(self.client.get("/api/documents").json()), 1)
        self.assertEqual(
            self.client.get(f"/api/documents/{doc_id}").json()["title"],
            "API Notes (Edited)",
        )
        r_upd = self.client.patch(
            f"/api/documents/{doc_id}", json={"content": "Updated content"}
        )
        self.assertEqual(r_upd.status_code, 200)
        self.assertEqual(r_upd.json()["content"], "Updated content")
        self.assertEqual(len(self.client.get("/api/documents/receipts").json()), 1)

        self.assertEqual(
            self.client.delete(f"/api/documents/{doc_id}").status_code, 200
        )
        self.assertEqual(self.client.get(f"/api/documents/{doc_id}").status_code, 404)

    def test_email_drafts_generate_crud_receipts_and_no_sending(self) -> None:
        mocked_email = EmailGenerateResponse(
            subject="Weekly Sync",
            body="Hello team,\n\nHere is the update.",
        )
        with patch.object(main, "generate_email_draft", return_value=mocked_email):
            r_gen = self.client.post(
                "/api/emails/generate",
                json={"recipient": "team@example.com", "purpose": "Weekly sync"},
            )
        self.assertEqual(r_gen.status_code, 200)
        exec_id = r_gen.json()["execution_id"]
        self.assertEqual(r_gen.json()["receipt"]["save_status"], "pending")
        self.assertEqual(self.client.get("/api/emails").json(), [])

        # Save draft explicitly
        r_save = self.client.post(
            "/api/emails",
            json={
                "recipient": "team@example.com",
                "cc": "lead@example.com",
                "subject": "Weekly Sync [Reviewed]",
                "body": r_gen.json()["body"],
                "execution_id": exec_id,
            },
        )
        self.assertEqual(r_save.status_code, 201)
        saved = r_save.json()
        draft_id = saved["id"]
        self.assertEqual(saved["status"], "draft")
        self.assertEqual(saved["receipt"]["save_status"], "saved")

        # Duplicate save rejected
        r_dup = self.client.post(
            "/api/emails",
            json={
                "recipient": "team@example.com",
                "subject": "Dup",
                "body": "Dup",
                "execution_id": exec_id,
            },
        )
        self.assertEqual(r_dup.status_code, 409)

        # List, retrieve, update, receipts, delete
        self.assertEqual(len(self.client.get("/api/emails").json()), 1)
        self.assertEqual(
            self.client.get(f"/api/emails/{draft_id}").json()["cc"],
            "lead@example.com",
        )
        r_upd = self.client.patch(
            f"/api/emails/{draft_id}",
            json={"subject": "Weekly Sync [Final Draft]"},
        )
        self.assertEqual(r_upd.status_code, 200)
        self.assertEqual(r_upd.json()["status"], "draft")
        self.assertEqual(len(self.client.get("/api/emails/receipts").json()), 1)

        # Validation & missing ID
        self.assertEqual(
            self.client.post(
                "/api/emails",
                json={"recipient": "  ", "subject": "S", "body": "B"},
            ).status_code,
            422,
        )
        self.assertEqual(self.client.get("/api/emails/999999").status_code, 404)

        self.assertEqual(
            self.client.delete(f"/api/emails/{draft_id}").status_code, 200
        )
        self.assertEqual(self.client.get(f"/api/emails/{draft_id}").status_code, 404)

    def test_calendar_crud_conflicts_override_timezone_and_receipts(self) -> None:
        # Naive datetime rejected
        r_naive = self.client.post(
            "/api/calendar/events",
            json={
                "title": "Naive Event",
                "start_datetime": "2026-12-26T10:00:00",
                "end_datetime": "2026-12-26T11:00:00",
                "all_day": False,
            },
        )
        self.assertEqual(r_naive.status_code, 422)

        # Create primary event
        r_ev1 = self.client.post(
            "/api/calendar/events",
            json={
                "title": "Architecture Sync",
                "start_datetime": "2026-12-26T10:00:00+05:30",
                "end_datetime": "2026-12-26T11:00:00+05:30",
                "all_day": False,
                "location": "Room A",
            },
        )
        self.assertEqual(r_ev1.status_code, 201)
        ev1_id = r_ev1.json()["id"]

        # Conflict check
        r_chk = self.client.post(
            "/api/calendar/conflicts/check",
            json={
                "start_datetime": "2026-12-26T10:30:00+05:30",
                "end_datetime": "2026-12-26T11:30:00+05:30",
                "all_day": False,
            },
        )
        self.assertEqual(r_chk.status_code, 200)
        self.assertTrue(r_chk.json()["has_conflict"])

        # Overlapping create without allow_conflict -> 409
        r_conflict = self.client.post(
            "/api/calendar/events",
            json={
                "title": "Overlapping Event",
                "start_datetime": "2026-12-26T10:30:00+05:30",
                "end_datetime": "2026-12-26T11:30:00+05:30",
                "all_day": False,
            },
        )
        self.assertEqual(r_conflict.status_code, 409)

        # Explicit conflict override -> 201
        r_override = self.client.post(
            "/api/calendar/events",
            json={
                "title": "Allowed Overlap",
                "start_datetime": "2026-12-26T10:30:00+05:30",
                "end_datetime": "2026-12-26T11:30:00+05:30",
                "all_day": False,
                "allow_conflict": True,
            },
        )
        self.assertEqual(r_override.status_code, 201)
        ev2_id = r_override.json()["id"]

        # List, retrieve, cancel, update, delete
        self.assertEqual(len(self.client.get("/api/calendar/events").json()), 2)
        self.assertEqual(
            self.client.get(f"/api/calendar/events/{ev1_id}").json()["location"],
            "Room A",
        )
        r_cancel = self.client.post(f"/api/calendar/events/{ev2_id}/cancel")
        self.assertEqual(r_cancel.status_code, 200)
        self.assertEqual(r_cancel.json()["status"], "cancelled")

        r_upd = self.client.patch(
            f"/api/calendar/events/{ev1_id}", json={"location": "Room B"}
        )
        self.assertEqual(r_upd.status_code, 200)
        self.assertEqual(r_upd.json()["location"], "Room B")

        self.assertEqual(
            self.client.delete(f"/api/calendar/events/{ev1_id}").status_code, 200
        )
        self.assertEqual(
            self.client.delete(f"/api/calendar/events/{ev2_id}").status_code, 200
        )
        self.assertEqual(self.client.get("/api/calendar/events").json(), [])

        # Receipts recorded for create, update, cancel, delete
        receipts = self.client.get("/api/calendar/receipts").json()
        ops = {r["operation"] for r in receipts}
        self.assertTrue({"create", "update", "cancel", "delete"}.issubset(ops))


if __name__ == "__main__":
    unittest.main()
