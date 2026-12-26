from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.tests.auth_test_helper import authenticate_client

from backend.app import db, main
from backend.app.schemas import (
    ReminderInterpretModelOutput,
    WorkflowPlanResponse,
)
from backend.app.services import sarvam_service


class RemindersTests(unittest.TestCase):
    """Tests for Step 17.3 Smart Reminders & Execution Engine Integration."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmpdir.name) / "test_reminders.db"
        db.init_db()
        self.client = authenticate_client(TestClient(main.app))

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmpdir.cleanup()

    def test_interpret_english_hindi_marathi_and_dst_conversion(self) -> None:
        cases = [
            (
                "Remind me tomorrow at 9 AM to finish my project.",
                "2026-12-25T19:00:00+05:30",
                "Asia/Kolkata",
                "Finish my project",
                "2026-12-26T09:00:00+05:30",
                "2026-12-26T03:30:00+00:00",
            ),
            (
                "DOIT, kal subah 9 baje mujhe project complete karne ki yaad dilana.",
                "2026-12-25T19:00:00+05:30",
                "Asia/Kolkata",
                "Complete project",
                "2026-12-26T09:00:00+05:30",
                "2026-12-26T03:30:00+00:00",
            ),
            (
                "उद्या सकाळी ९ वाजता मला प्रोजेक्ट पूर्ण करण्याची आठवण करून दे.",
                "2026-12-25T19:00:00+05:30",
                "Asia/Kolkata",
                "प्रोजेक्ट पूर्ण करणे",
                "2026-12-26T09:00:00+05:30",
                "2026-12-26T03:30:00+00:00",
            ),
            # DST spring-forward in America/New_York (2026-03-08 is EDT -04:00 after 2am)
            (
                "Remind me on March 9 at 9 AM",
                "2026-03-07T10:00:00-05:00",
                "America/New_York",
                "Morning check-in",
                "2026-03-09T09:00:00",
                "2026-03-09T13:00:00+00:00",
            ),
        ]
        for req_text, local_now, tz_name, title, remind_local, expected_utc in cases:
            with self.subTest(req_text=req_text):
                mocked = ReminderInterpretModelOutput(
                    needs_clarification=False,
                    is_recurring=False,
                    title=title,
                    remind_at_local=remind_local,
                    timezone=tz_name,
                )
                with patch.object(
                    sarvam_service, "interpret_reminder_request", return_value=mocked
                ):
                    resp = self.client.post(
                        "/api/reminders/interpret",
                        json={
                            "request": req_text,
                            "local_now": local_now,
                            "timezone_name": tz_name,
                        },
                    )
                self.assertEqual(resp.status_code, 200)
                body = resp.json()
                self.assertFalse(body["needs_clarification"])
                self.assertEqual(body["remind_at_utc"], expected_utc)
                self.assertEqual(body["timezone"], tz_name)

    def test_recurring_and_ambiguous_requests_require_clarification(self) -> None:
        recurring = ReminderInterpretModelOutput(
            needs_clarification=True,
            is_recurring=True,
            clarification_question="Only one-time reminders are supported. Which single Monday?",
            title="Weekly standup",
        )
        with patch.object(
            sarvam_service, "interpret_reminder_request", return_value=recurring
        ):
            resp = self.client.post(
                "/api/reminders/interpret",
                json={
                    "request": "Remind me every Monday at 8 AM.",
                    "local_now": "2026-12-25T19:00:00+05:30",
                },
            )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["needs_clarification"])
        self.assertTrue(resp.json()["is_recurring"])
        self.assertEqual(self.client.get("/api/reminders").json(), [])

    def test_crud_filters_due_notifications_and_idempotency(self) -> None:
        # Invalid timestamp rejected
        self.assertEqual(
            self.client.post(
                "/api/reminders",
                json={"title": "Bad", "remind_at": "not-a-date", "timezone": "UTC"},
            ).status_code,
            422,
        )

        # Create overdue and upcoming reminders
        r_past = self.client.post(
            "/api/reminders",
            json={
                "title": "Call Rahul",
                "remind_at": "2026-12-25T10:00:00+05:30",
                "timezone": "Asia/Kolkata",
                "idempotency_key": "rem-key-1",
            },
        )
        self.assertEqual(r_past.status_code, 201)
        past_id = r_past.json()["id"]

        # Duplicate idempotency_key returns same reminder without creating a second row
        r_dup = self.client.post(
            "/api/reminders",
            json={
                "title": "Call Rahul",
                "remind_at": "2026-12-25T10:00:00+05:30",
                "timezone": "Asia/Kolkata",
                "idempotency_key": "rem-key-1",
            },
        )
        self.assertEqual(r_dup.status_code, 201)
        self.assertEqual(r_dup.json()["id"], past_id)
        self.assertEqual(len(self.client.get("/api/reminders").json()), 1)

        r_future = self.client.post(
            "/api/reminders",
            json={
                "title": "Submit demo",
                "remind_at": "2026-12-26T15:00:00+05:30",
                "timezone": "Asia/Kolkata",
            },
        )
        self.assertEqual(r_future.status_code, 201)
        future_id = r_future.json()["id"]

        now_ref = "2026-12-25T14:00:00+00:00"
        self.assertEqual(
            [r["id"] for r in self.client.get("/api/reminders/due", params={"now_utc": now_ref}).json()],
            [past_id],
        )
        self.assertEqual(
            [r["id"] for r in self.client.get("/api/reminders", params={"filter": "overdue", "now_utc": now_ref}).json()],
            [past_id],
        )
        self.assertEqual(
            [r["id"] for r in self.client.get("/api/reminders", params={"filter": "upcoming", "now_utc": now_ref}).json()],
            [future_id],
        )

        # Update, complete, dismiss, delete
        self.assertEqual(
            self.client.patch(
                f"/api/reminders/{future_id}", json={"title": "Submit final demo"}
            ).json()["title"],
            "Submit final demo",
        )
        self.assertEqual(
            self.client.post(f"/api/reminders/{past_id}/complete").json()["status"],
            "completed",
        )
        self.assertEqual(
            self.client.post(f"/api/reminders/{future_id}/dismiss").json()["status"],
            "dismissed",
        )
        self.assertEqual(self.client.delete(f"/api/reminders/{past_id}").status_code, 200)
        self.assertEqual(self.client.get(f"/api/reminders/{past_id}").status_code, 404)

    def test_workflow_create_reminder_requires_approval_and_is_idempotent(self) -> None:
        plan = WorkflowPlanResponse.model_validate(
            {
                "goal": "Create a reminder",
                "steps": [
                    {
                        "step_number": 1,
                        "tool_name": "create_reminder",
                        "description": "Remind user tomorrow at 9 AM",
                        "inputs": {
                            "title": "Finish project",
                            "remind_at": "2026-12-26T09:00:00+05:30",
                            "timezone": "Asia/Kolkata",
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
                json={"instruction": "Remind me tomorrow at 9 AM to finish my project"},
            ).json()

        self.assertEqual(wf["status"], "awaiting_approval")
        self.assertEqual(self.client.get("/api/reminders").json(), [])

        step_id = wf["steps"][0]["id"]
        approved = self.client.post(
            f"/api/workflows/{wf['id']}/steps/{step_id}/approve",
            json={"approved": True},
        ).json()
        self.assertEqual(approved["status"], "completed")
        self.assertEqual(approved["steps"][0]["status"], "completed")
        reminders = self.client.get("/api/reminders").json()
        self.assertEqual(len(reminders), 1)
        self.assertEqual(reminders[0]["title"], "Finish project")
        self.assertEqual(reminders[0]["remind_at_utc"], "2026-12-26T03:30:00+00:00")
        self.assertEqual(reminders[0]["source"], "workflow")

    def test_upcoming_overdue_due_endpoints_and_utc_boundaries(self) -> None:
        # 1. Past reminder (+05:30 -> 04:30 UTC)
        r_past = self.client.post(
            "/api/reminders",
            json={
                "title": "Overdue task",
                "remind_at": "2026-12-25T10:00:00+05:30",
                "timezone": "Asia/Kolkata",
            },
        ).json()
        # 2. Exact boundary reminder (14:00:00+00:00)
        r_exact = self.client.post(
            "/api/reminders",
            json={
                "title": "Exact boundary",
                "remind_at": "2026-12-25T14:00:00+00:00",
                "timezone": "UTC",
            },
        ).json()
        # 3. Future reminder (-05:00 -> 19:00 UTC)
        r_future = self.client.post(
            "/api/reminders",
            json={
                "title": "Upcoming NY",
                "remind_at": "2026-12-25T14:00:00-05:00",
                "timezone": "America/New_York",
            },
        ).json()
        # 4. Completed & dismissed reminders that are in the past/future
        r_done = self.client.post(
            "/api/reminders",
            json={
                "title": "Completed past",
                "remind_at": "2026-12-25T08:00:00+00:00",
                "timezone": "UTC",
            },
        ).json()
        self.client.post(f"/api/reminders/{r_done['id']}/complete")
        r_dismissed = self.client.post(
            "/api/reminders",
            json={
                "title": "Dismissed future",
                "remind_at": "2026-12-26T08:00:00+00:00",
                "timezone": "UTC",
            },
        ).json()
        self.client.post(f"/api/reminders/{r_dismissed['id']}/dismiss")

        now_ref = "2026-12-25T14:00:00+00:00"
        upcoming = self.client.get(
            "/api/reminders/upcoming", params={"now_utc": now_ref}
        )
        overdue = self.client.get(
            "/api/reminders/overdue", params={"now_utc": now_ref}
        )
        due = self.client.get("/api/reminders/due", params={"now_utc": now_ref})

        self.assertEqual(upcoming.status_code, 200)
        self.assertEqual(overdue.status_code, 200)
        self.assertEqual(due.status_code, 200)

        self.assertEqual([r["id"] for r in upcoming.json()], [r_future["id"]])
        self.assertEqual(
            [r["id"] for r in overdue.json()], [r_past["id"], r_exact["id"]]
        )
        self.assertEqual(
            [r["id"] for r in due.json()], [r_past["id"], r_exact["id"]]
        )

    def test_step_24_1_asia_calcutta_alias_normalization_and_dst_conversion(self) -> None:
        # 1. Exact Step 24.1 failure reproduction: naive local datetime + Asia/Calcutta
        r_calcutta = self.client.post(
            "/api/reminders",
            json={
                "title": "Step 24.1 Live Prod QA Reminder",
                "remind_at": "2026-12-27T09:00",
                "timezone": "Asia/Calcutta",
                "source": "ai_interpret",
            },
        )
        self.assertEqual(r_calcutta.status_code, 201, r_calcutta.text)
        body = r_calcutta.json()
        self.assertEqual(body["timezone"], "Asia/Kolkata")
        self.assertEqual(body["remind_at_utc"], "2026-12-27T03:30:00+00:00")

        # 2. Canonical Asia/Kolkata works identically
        r_kolkata = self.client.post(
            "/api/reminders",
            json={
                "title": "Canonical Kolkata Reminder",
                "remind_at": "2026-12-27T09:00",
                "timezone": "Asia/Kolkata",
                "source": "manual",
            },
        )
        self.assertEqual(r_kolkata.status_code, 201)
        self.assertEqual(r_kolkata.json()["remind_at_utc"], "2026-12-27T03:30:00+00:00")

        # 3. Valid unrelated timezone with DST (EDT -04:00 in July vs EST -05:00 in Dec)
        r_dst_summer = self.client.post(
            "/api/reminders",
            json={
                "title": "NY Summer",
                "remind_at": "2026-07-15T10:00",
                "timezone": "America/New_York",
            },
        )
        self.assertEqual(r_dst_summer.status_code, 201)
        self.assertEqual(r_dst_summer.json()["remind_at_utc"], "2026-07-15T14:00:00+00:00")

        # 4. Invalid timezone rejected with 422 (never silently substitutes UTC)
        r_invalid = self.client.post(
            "/api/reminders",
            json={
                "title": "Bad TZ",
                "remind_at": "2026-12-27T09:00",
                "timezone": "Invalid/Mars_City",
            },
        )
        self.assertEqual(r_invalid.status_code, 422)

    def test_interpret_with_asia_calcutta_followed_by_save(self) -> None:
        fake_raw = ReminderInterpretModelOutput(
            needs_clarification=False,
            is_recurring=False,
            title="Review notes",
            remind_at_local="2026-12-27T09:00",
            timezone="Asia/Calcutta",
        )
        with patch.object(
            sarvam_service,
            "interpret_reminder_request",
            return_value=fake_raw,
        ):
            interp = self.client.post(
                "/api/reminders/interpret",
                json={
                    "request": "Remind me tomorrow at 9 AM to review notes",
                    "local_now": "2026-12-26T10:00:00+05:30",
                    "timezone_name": "Asia/Calcutta",
                },
            )
        self.assertEqual(interp.status_code, 200)
        interp_data = interp.json()
        self.assertEqual(interp_data["timezone"], "Asia/Kolkata")
        self.assertEqual(interp_data["remind_at_utc"], "2026-12-27T03:30:00+00:00")

        saved = self.client.post(
            "/api/reminders",
            json={
                "title": interp_data["title"],
                "remind_at": interp_data["remind_at_local"],
                "timezone": interp_data["timezone"],
                "source": "ai_interpret",
            },
        )
        self.assertEqual(saved.status_code, 201)
        self.assertEqual(saved.json()["timezone"], "Asia/Kolkata")


if __name__ == "__main__":
    unittest.main()
