from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend.tests.auth_test_helper import authenticate_client

from backend.app import db, main


class ProactiveBriefingAndInsightsTests(unittest.TestCase):
    """Tests for Step 18.2 Proactive Personal Assistant & Daily Briefing."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmpdir.name) / "test_proactive.db"
        db.init_db()
        self.client = authenticate_client(TestClient(main.app))

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmpdir.cleanup()

    def test_daily_briefing_and_deterministic_insights_with_dismiss_and_settings(self) -> None:
        # 1. Seed real records across Tasks, Reminders, Calendar (with conflict), and Memory
        t_overdue = self.client.post(
            "/api/tasks",
            json={
                "title": "Submit audit report",
                "deadline": "2026-12-25T08:00:00+05:30",
                "priority": "high",
            },
        ).json()
        t_unsched = self.client.post(
            "/api/tasks",
            json={"title": "Refactor auth module", "priority": "high"},
        ).json()

        r_over = self.client.post(
            "/api/reminders",
            json={
                "title": "Call mentor",
                "remind_at": "2026-12-25T09:00:00+05:30",
                "timezone": "Asia/Kolkata",
            },
        ).json()
        r_soon = self.client.post(
            "/api/reminders",
            json={
                "title": "Standup prep",
                "remind_at": "2026-12-25T11:30:00+05:30",
                "timezone": "Asia/Kolkata",
            },
        ).json()

        ev1 = self.client.post(
            "/api/calendar/events",
            json={
                "title": "Design Sync",
                "start_datetime": "2026-12-25T14:00:00+05:30",
                "end_datetime": "2026-12-25T15:00:00+05:30",
                "all_day": False,
            },
        ).json()
        ev2 = self.client.post(
            "/api/calendar/events",
            json={
                "title": "Client Call",
                "start_datetime": "2026-12-25T14:30:00+05:30",
                "end_datetime": "2026-12-25T15:30:00+05:30",
                "all_day": False,
                "allow_conflict": True,
            },
        ).json()

        mem = self.client.post(
            "/api/memories",
            json={"memory_type": "project", "content": "ResumeMatch AI"},
        ).json()

        local_now = "2026-12-25T10:30:00+05:30"

        # 2. Verify Daily Briefing (English)
        briefing = self.client.get(
            "/api/agent/briefing", params={"local_now": local_now}
        )
        self.assertEqual(briefing.status_code, 200)
        b = briefing.json()
        self.assertEqual(len(b["todays_events"]), 2)
        self.assertEqual(len(b["overdue_items"]), 2)
        self.assertEqual(len(b["upcoming_reminders"]), 1)
        self.assertEqual(len(b["project_context"]), 1)
        self.assertEqual(b["project_context"][0]["source_ref"], f"memory:#{mem['id']}")
        self.assertEqual(b["todays_events"][0]["source_ref"], f"calendar_event:#{ev1['id']}")

        # Multilingual briefing summary (Hindi & Marathi) preserving original titles
        b_hi = self.client.get(
            "/api/agent/briefing",
            params={"local_now": local_now, "language": "hi-IN"},
        ).json()
        self.assertIn("कैलेंडर", b_hi["summary"])
        self.assertEqual(b_hi["todays_events"][0]["title"], "Design Sync")

        # 3. Verify Proactive Insights
        insights = self.client.get(
            "/api/agent/insights", params={"local_now": local_now}
        ).json()
        categories = {i["category"] for i in insights}
        self.assertIn("overdue_task", categories)
        self.assertIn("overdue_reminder", categories)
        self.assertIn("approaching_reminder", categories)
        self.assertIn("unscheduled_task", categories)
        self.assertIn("calendar_conflict", categories)
        self.assertIn("project_pending", categories)
        self.assertTrue(all(i["requires_approval"] for i in insights))

        # 4. Dismiss one insight and verify persistence
        target_id = f"overdue-task-{t_overdue['id']}"
        d_resp = self.client.post(f"/api/agent/insights/{target_id}/dismiss")
        self.assertEqual(d_resp.status_code, 200)
        insights_after = self.client.get(
            "/api/agent/insights", params={"local_now": local_now}
        ).json()
        self.assertNotIn(target_id, {i["id"] for i in insights_after})

        # 5. Disable proactive suggestions -> empty list
        s_upd = self.client.patch(
            "/api/agent/proactive/settings",
            json={"enabled": False, "suggestion_frequency": "low"},
        )
        self.assertEqual(s_upd.status_code, 200)
        self.assertFalse(s_upd.json()["enabled"])
        self.assertEqual(
            self.client.get(
                "/api/agent/insights", params={"local_now": local_now}
            ).json(),
            [],
        )

    def test_goal_progress_overdue_blocked_and_failed_workflow_in_briefing_and_insights(self) -> None:
        # Empty workspace briefing should succeed cleanly
        empty_b = self.client.get(
            "/api/agent/briefing",
            params={"local_now": "2026-12-25T10:30:00+05:30"},
        )
        self.assertEqual(empty_b.status_code, 200)
        self.assertEqual(empty_b.json()["active_goals"], [])
        self.assertEqual(empty_b.json()["failed_workflows"], [])

        # Create a linked task + active overdue goal + blocked step
        linked_task = self.client.post(
            "/api/tasks", json={"title": "Draft launch notes", "priority": "normal"}
        ).json()
        g_active = self.client.post(
            "/api/goals",
            json={
                "title": "Launch v2",
                "target_date": "2026-12-25T09:00:00+05:30",
                "steps": [
                    {"title": "Step 1 done", "linked_task_id": linked_task["id"]},
                    {"title": "Step 2 blocked"},
                ],
            },
        ).json()
        s1_id = g_active["steps"][0]["id"]
        s2_id = g_active["steps"][1]["id"]
        self.client.patch(
            f"/api/goals/{g_active['id']}/steps/{s1_id}", json={"status": "completed"}
        )
        self.client.patch(
            f"/api/goals/{g_active['id']}/steps/{s2_id}", json={"status": "blocked"}
        )

        # Create a completed goal — must NOT appear in active_goals
        g_done = self.client.post(
            "/api/goals",
            json={"title": "Completed Goal", "steps": [{"title": "Only step"}]},
        ).json()
        self.client.patch(
            f"/api/goals/{g_done['id']}/steps/{g_done['steps'][0]['id']}",
            json={"status": "completed"},
        )
        self.client.patch(
            f"/api/goals/{g_done['id']}/status", json={"status": "completed"}
        )

        # Seed a failed workflow directly in SQLite
        with db.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO agent_workflows (
                    user_id, user_instruction, goal, status, created_at, updated_at
                )
                VALUES (
                    (SELECT id FROM users WHERE role = 'owner' LIMIT 1),
                    ?, ?, 'failed', ?, ?
                )
                """,
                (
                    "Deploy staging",
                    "Deploy staging",
                    "2026-12-25T04:00:00+00:00",
                    "2026-12-25T04:05:00+00:00",
                ),
            )

        # Enable high frequency so all insights surface
        self.client.patch(
            "/api/agent/proactive/settings",
            json={"enabled": True, "suggestion_frequency": "high"},
        )

        local_now = "2026-12-25T10:30:00+05:30"
        b = self.client.get(
            "/api/agent/briefing", params={"local_now": local_now}
        ).json()
        self.assertEqual(len(b["active_goals"]), 1)
        self.assertEqual(b["active_goals"][0]["title"], "Launch v2")
        self.assertIn("1/2 milestones (50%)", b["active_goals"][0]["detail"])
        self.assertIn("1 linked task(s)", b["active_goals"][0]["detail"])
        self.assertEqual(len(b["failed_workflows"]), 1)
        self.assertTrue(
            any(o["source_ref"] == f"goal:#{g_active['id']}" for o in b["overdue_items"])
        )

        insights = self.client.get(
            "/api/agent/insights", params={"local_now": local_now}
        ).json()
        cats = {i["category"] for i in insights}
        self.assertIn("goal_overdue", cats)
        self.assertIn("goal_blocked", cats)
        self.assertIn("failed_workflow", cats)

        # Dismiss goal_blocked insight and confirm persistence
        d_res = self.client.post(f"/api/agent/insights/goal-blocked-{g_active['id']}/dismiss")
        self.assertEqual(d_res.status_code, 200)
        insights_after = self.client.get(
            "/api/agent/insights", params={"local_now": local_now}
        ).json()
        self.assertNotIn(
            f"goal-blocked-{g_active['id']}", {i["id"] for i in insights_after}
        )


if __name__ == "__main__":
    unittest.main()
