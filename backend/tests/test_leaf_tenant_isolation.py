import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app import db, main
from backend.app.schemas import (
    DocumentCreate,
    DocumentGenerateResponse,
    EmailDraftCreate,
    EmailGenerateResponse,
    MemoryCreate,
    ResearchSource,
    ResearchSynthesis,
    SmartScheduleInterpretation,
    SmartScheduleRequest,
)
from backend.app.services import (
    auth_service,
    calendar_service,
    document_receipt_service,
    document_service,
    email_receipt_service,
    email_service,
    memory_service,
    research_service,
    scheduling_service,
)

os.environ.setdefault("DATABASE_URL", "")


class LeafServiceTenantIsolationTests(unittest.TestCase):
    """Verify strict User A vs User B isolation across all 8 leaf services."""

    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmp_dir.name) / "test_leaf_isolation.db"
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
        os.environ["DOIT_SESSION_SECRET"] = "test-leaf-isolation-secret-32-chars"
        auth_service.reset_login_rate_limits()

        self.client_a = TestClient(main.app)
        self.client_b = TestClient(main.app)

        reg_a = self.client_a.post(
            "/api/auth/register",
            json={"email": "leafa@example.com", "password": "UserAStrongPass!2026"},
        )
        self.assertEqual(reg_a.status_code, 201)
        self.user_a_id = reg_a.json()["user"]["id"]

        reg_b = self.client_b.post(
            "/api/auth/register",
            json={"email": "leafb@example.com", "password": "UserBStrongPass!2026"},
        )
        self.assertEqual(reg_b.status_code, 201)
        self.user_b_id = reg_b.json()["user"]["id"]

    def tearDown(self) -> None:
        for k, val in self._env_backup.items():
            if val is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = val
        db.DB_PATH = self._orig_db_path
        self._tmp_dir.cleanup()

    def test_documents_and_receipts_isolated_between_users(self) -> None:
        with patch.object(
            main,
            "generate_document_draft",
            return_value=DocumentGenerateResponse(
                title="User A Secret Spec",
                content="Confidential architecture notes for User A.",
                document_type="note",
            ),
        ):
            gen = self.client_a.post(
                "/api/documents/generate",
                json={"instruction": "Write a secret spec"},
            )
        self.assertEqual(gen.status_code, 200)
        exec_id = gen.json()["receipt"]["execution_id"]

        # User B cannot see User A's receipt or save with User A's execution_id
        self.assertEqual(self.client_b.get("/api/documents/receipts").json(), [])
        foreign_exec = self.client_b.post(
            "/api/documents/execute",
            json={
                "execution_id": exec_id,
                "approved": True,
                "title": "Hijacked",
                "content": "Should fail",
                "document_type": "note",
            },
        )
        self.assertEqual(foreign_exec.status_code, 404)

        # User A saves their document
        saved = self.client_a.post(
            "/api/documents/execute",
            json={
                "execution_id": exec_id,
                "approved": True,
                "title": "User A Secret Spec",
                "content": "Confidential architecture notes for User A.",
                "document_type": "note",
            },
        )
        self.assertEqual(saved.status_code, 201)
        doc_id = saved.json()["document"]["id"]

        # User B cannot list, read, update, or delete User A's document
        self.assertEqual(self.client_b.get("/api/documents").json(), [])
        self.assertEqual(self.client_b.get(f"/api/documents/{doc_id}").status_code, 404)
        self.assertEqual(
            self.client_b.patch(
                f"/api/documents/{doc_id}", json={"title": "Tampered"}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client_b.delete(f"/api/documents/{doc_id}").status_code, 404
        )
        self.assertEqual(
            self.client_a.get(f"/api/documents/{doc_id}").json()["title"],
            "User A Secret Spec",
        )

    def test_emails_and_receipts_isolated_between_users(self) -> None:
        with patch.object(
            main,
            "generate_email_draft",
            return_value=EmailGenerateResponse(
                subject="User A Quarterly Update",
                body="Private financial summary for User A.",
            ),
        ):
            gen = self.client_a.post(
                "/api/emails/generate",
                json={"recipient": "ceo@example.com", "purpose": "Quarterly update"},
            )
        self.assertEqual(gen.status_code, 200)
        exec_id = gen.json()["execution_id"]

        # User B cannot see User A's email receipt or save with User A's execution_id
        self.assertEqual(self.client_b.get("/api/emails/receipts").json(), [])
        foreign_save = self.client_b.post(
            "/api/emails",
            json={
                "recipient": "attacker@example.com",
                "subject": "Hijacked",
                "body": "Should fail",
                "execution_id": exec_id,
            },
        )
        self.assertEqual(foreign_save.status_code, 404)

        saved = self.client_a.post(
            "/api/emails",
            json={
                "recipient": "ceo@example.com",
                "subject": "User A Quarterly Update",
                "body": "Private financial summary for User A.",
                "execution_id": exec_id,
            },
        )
        self.assertEqual(saved.status_code, 201)
        email_id = saved.json()["id"]

        # User B cannot list, read, update, or delete User A's draft
        self.assertEqual(self.client_b.get("/api/emails").json(), [])
        self.assertEqual(self.client_b.get(f"/api/emails/{email_id}").status_code, 404)
        self.assertEqual(
            self.client_b.patch(
                f"/api/emails/{email_id}", json={"subject": "Tampered"}
            ).status_code,
            404,
        )
        self.assertEqual(self.client_b.delete(f"/api/emails/{email_id}").status_code, 404)

    def test_research_and_receipts_isolated_between_users(self) -> None:
        fake_sources = [
            ResearchSource(
                title="Private Research Source",
                url="https://example.com/private",
                domain="example.com",
                snippet="Snippet",
            )
        ]
        fake_synthesis = ResearchSynthesis(
            summary="User A research summary.",
            key_findings=["Finding 1"],
            conclusion="Conclusion for User A.",
            has_conflicting_sources=False,
        )
        class _FakeProvider:
            def search(self, query: str, max_results: int = 5) -> list[ResearchSource]:
                return fake_sources

        with patch.object(
            research_service, "get_search_provider", return_value=_FakeProvider()
        ), patch.object(
            research_service, "synthesize_research", return_value=fake_synthesis
        ):
            res = self.client_a.post(
                "/api/research", json={"query": "User A proprietary topic"}
            )
        self.assertEqual(res.status_code, 200)
        research_id = res.json()["record"]["id"]

        # User B cannot list, inspect, delete, or see receipts for User A's research
        self.assertEqual(self.client_b.get("/api/research/history").json(), [])
        self.assertEqual(self.client_b.get("/api/research/receipts").json(), [])
        self.assertEqual(
            self.client_b.get(f"/api/research/{research_id}").status_code, 404
        )
        self.assertEqual(
            self.client_b.delete(f"/api/research/{research_id}").status_code, 404
        )
        self.assertEqual(
            self.client_a.get(f"/api/research/{research_id}").status_code, 200
        )

    def test_calendar_conflicts_availability_smart_schedule_and_receipts_isolated(
        self,
    ) -> None:
        # User A books 10:00-11:00 UTC on 2026-12-26
        ev_a = self.client_a.post(
            "/api/calendar/events",
            json={
                "title": "User A Private 1:1",
                "start_datetime": "2026-12-26T10:00:00+00:00",
                "end_datetime": "2026-12-26T11:00:00+00:00",
            },
        )
        self.assertEqual(ev_a.status_code, 201)
        event_id = ev_a.json()["id"]

        # User B sees empty calendar and receipts, and cannot read/update/cancel/delete A's event
        self.assertEqual(self.client_b.get("/api/calendar/events").json(), [])
        self.assertEqual(self.client_b.get("/api/calendar/receipts").json(), [])
        self.assertEqual(
            self.client_b.get(f"/api/calendar/events/{event_id}").status_code, 404
        )
        self.assertEqual(
            self.client_b.patch(
                f"/api/calendar/events/{event_id}", json={"title": "Hijacked"}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client_b.post(f"/api/calendar/events/{event_id}/cancel").status_code,
            404,
        )
        self.assertEqual(
            self.client_b.delete(f"/api/calendar/events/{event_id}").status_code, 404
        )

        # User A's conflict check detects conflict, while User B has NO conflict at the same time
        conflict_a = self.client_a.post(
            "/api/calendar/conflicts/check",
            json={
                "start_datetime": "2026-12-26T10:15:00+00:00",
                "end_datetime": "2026-12-26T10:45:00+00:00",
            },
        )
        self.assertTrue(conflict_a.json()["has_conflict"])

        conflict_b = self.client_b.post(
            "/api/calendar/conflicts/check",
            json={
                "start_datetime": "2026-12-26T10:15:00+00:00",
                "end_datetime": "2026-12-26T10:45:00+00:00",
            },
        )
        self.assertFalse(conflict_b.json()["has_conflict"])

        # User B can book the same slot without conflict
        ev_b = self.client_b.post(
            "/api/calendar/events",
            json={
                "title": "User B Standup",
                "start_datetime": "2026-12-26T10:00:00+00:00",
                "end_datetime": "2026-12-26T11:00:00+00:00",
            },
        )
        self.assertEqual(ev_b.status_code, 201)

        # Availability for User A skips 10:00-11:00, while User B's availability respects only User B's event
        avail_a = self.client_a.post(
            "/api/calendar/availability",
            json={
                "start_datetime": "2026-12-26T09:00:00+00:00",
                "end_datetime": "2026-12-26T12:00:00+00:00",
                "duration_minutes": 60,
            },
        )
        self.assertEqual(avail_a.status_code, 200)
        slot_starts_a = [s["start_datetime"] for s in avail_a.json()["available_slots"]]
        self.assertNotIn("2026-12-26T10:00:00+00:00", slot_starts_a)

        # Smart Schedule respects only the requesting user's events
        mocked_interp = SmartScheduleInterpretation(
            needs_clarification=False,
            title="Morning Sync",
            time_period="morning",
            range_start="2026-12-26T08:00:00+00:00",
            range_end="2026-12-26T12:00:00+00:00",
            duration_minutes=60,
        )
        with patch.object(
            scheduling_service,
            "interpret_scheduling_request",
            return_value=mocked_interp,
        ):
            sched_a = self.client_a.post(
                "/api/calendar/smart-schedule",
                json={
                    "request": "Schedule 1h morning sync",
                    "local_now": "2026-12-26T07:00:00+00:00",
                },
            )
            self.assertEqual(sched_a.status_code, 200)
            self.assertEqual(
                sched_a.json()["suggested_slots"][0]["start_datetime"],
                "2026-12-26T08:00:00+00:00",
            )

    def test_memories_and_conversational_capture_isolated_between_users(self) -> None:
        # User A saves a memory and dismisses a suggestion
        mem_a = self.client_a.post(
            "/api/memories",
            json={
                "memory_type": "project",
                "content": "User A is building Project Phoenix",
                "language": "en-IN",
            },
        )
        self.assertEqual(mem_a.status_code, 201)
        mem_id = mem_a.json()["id"]

        # User B cannot list, search, get, update, or delete User A's memory
        self.assertEqual(self.client_b.get("/api/memories").json(), [])
        self.assertEqual(
            self.client_b.post(
                "/api/memories/search", json={"query": "Phoenix", "limit": 5}
            ).json(),
            [],
        )
        self.assertEqual(self.client_b.get(f"/api/memories/{mem_id}").status_code, 404)
        self.assertEqual(
            self.client_b.patch(
                f"/api/memories/{mem_id}", json={"content": "Hijacked"}
            ).status_code,
            404,
        )
        self.assertEqual(self.client_b.delete(f"/api/memories/{mem_id}").status_code, 404)

        # User A declines an inferred suggestion ("I prefer concise summaries")
        cap_a = self.client_a.post(
            "/api/memories/capture",
            json={"instruction": "I prefer concise summaries"},
        )
        self.assertEqual(cap_a.json()["action"], "suggest_confirm")
        self.client_a.post(
            "/api/memories/capture/confirm",
            json={
                "accepted": False,
                "suggestion_key": cap_a.json()["suggestion_key"],
                "memory": cap_a.json()["suggested_memory"],
            },
        )
        # User A no longer gets that suggestion
        cap_a_again = self.client_a.post(
            "/api/memories/capture",
            json={"instruction": "I prefer concise summaries"},
        )
        self.assertEqual(cap_a_again.json()["action"], "none")

        # User B still gets the suggestion because User A's dismissal is tenant-scoped
        cap_b = self.client_b.post(
            "/api/memories/capture",
            json={"instruction": "I prefer concise summaries"},
        )
        self.assertEqual(cap_b.json()["action"], "suggest_confirm")

    def test_leaf_services_fail_closed_on_invalid_user_id(self) -> None:
        for bad_uid in (0, -1, True):  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                document_service.list_documents(user_id=bad_uid)
            with self.assertRaises(ValueError):
                document_service.create_document(
                    DocumentCreate(title="T", content="C", document_type="note"),
                    user_id=bad_uid,
                )
            with self.assertRaises(ValueError):
                document_receipt_service.list_receipts(user_id=bad_uid)
            with self.assertRaises(ValueError):
                email_service.list_email_drafts(user_id=bad_uid)
            with self.assertRaises(ValueError):
                email_service.create_email_draft(
                    EmailDraftCreate(subject="S", body="B"), user_id=bad_uid
                )
            with self.assertRaises(ValueError):
                email_receipt_service.list_receipts(user_id=bad_uid)
            with self.assertRaises(ValueError):
                research_service.list_research_records(user_id=bad_uid)
            with self.assertRaises(ValueError):
                calendar_service.list_events(user_id=bad_uid)
            with self.assertRaises(ValueError):
                scheduling_service.suggest_schedule(
                    SmartScheduleRequest(request="Schedule 30m tomorrow"),
                    user_id=bad_uid,
                )
            with self.assertRaises(ValueError):
                memory_service.create_memory(
                    MemoryCreate(memory_type="fact", content="Test"),
                    user_id=bad_uid,
                )
            with self.assertRaises(ValueError):
                memory_service.list_memories(user_id=bad_uid)


if __name__ == "__main__":
    unittest.main()
