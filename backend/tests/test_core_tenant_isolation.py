import os
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend.app import db, main
from backend.app.services import auth_service

os.environ.setdefault("DATABASE_URL", "")


class CoreTenantIsolationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp_dir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmp_dir.name) / "test_core_isolation.db"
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
        os.environ["DOIT_SESSION_SECRET"] = "test-core-isolation-secret-32-chars-min"
        auth_service.reset_login_rate_limits()

        self.client_a = TestClient(main.app)
        self.client_b = TestClient(main.app)
        reg_a = self.client_a.post(
            "/api/auth/register",
            json={"email": "usera@example.com", "password": "UserAStrongPass!2026"},
        )
        self.assertEqual(reg_a.status_code, 201)
        self.user_a_id = reg_a.json()["user"]["id"]

        reg_b = self.client_b.post(
            "/api/auth/register",
            json={"email": "userb@example.com", "password": "UserBStrongPass!2026"},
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

    def test_tasks_strict_tenant_isolation_and_override_rejection(self) -> None:
        # User A creates tasks (including via /api/agent/execute) with spoofed user_id
        t1 = self.client_a.post(
            f"/api/tasks?user_id={self.user_b_id}",
            json={"title": "User A secret task", "priority": "high", "user_id": self.user_b_id},
            headers={"X-User-Id": str(self.user_b_id)},
        )
        self.assertEqual(t1.status_code, 201)
        task_a_id = t1.json()["id"]

        t2 = self.client_a.post(
            "/api/agent/execute",
            json={"title": "User A executed task", "priority": "normal", "approved": True},
        )
        self.assertEqual(t2.status_code, 201)

        # User B sees empty task list
        self.assertEqual(self.client_b.get("/api/tasks").json(), [])

        # User B gets 404 on every single-record task endpoint for User A's task
        self.assertEqual(self.client_b.get(f"/api/tasks/{task_a_id}").status_code, 404)
        self.assertEqual(
            self.client_b.patch(f"/api/tasks/{task_a_id}", json={"title": "Hacked"}).status_code,
            404,
        )
        self.assertEqual(self.client_b.patch(f"/api/tasks/{task_a_id}/complete").status_code, 404)
        self.assertEqual(self.client_b.delete(f"/api/tasks/{task_a_id}").status_code, 404)

        # User A's task remains intact
        check_a = self.client_a.get(f"/api/tasks/{task_a_id}")
        self.assertEqual(check_a.status_code, 200)
        self.assertEqual(check_a.json()["title"], "User A secret task")
        self.assertEqual(check_a.json()["status"], "pending")

    def test_goals_steps_and_linked_tasks_strict_tenant_isolation(self) -> None:
        task_a = self.client_a.post("/api/tasks", json={"title": "User A Task"}).json()
        goal_a_resp = self.client_a.post(
            "/api/goals",
            json={
                "title": "User A Goal",
                "steps": [
                    {"title": "Step 1", "linked_task_id": task_a["id"]},
                ],
            },
        )
        self.assertEqual(goal_a_resp.status_code, 201)
        goal_a = goal_a_resp.json()
        goal_a_id = goal_a["id"]
        step_a_id = goal_a["steps"][0]["id"]

        # User B sees no goals and no follow-through alerts
        self.assertEqual(self.client_b.get("/api/goals").json(), [])
        ft_b = self.client_b.get("/api/goals/follow-through").json()
        self.assertEqual(ft_b["active_goals"], 0)
        self.assertEqual(ft_b["alerts"], [])

        # User B cannot read, update, execute, or mutate User A's goal or step
        self.assertEqual(self.client_b.get(f"/api/goals/{goal_a_id}").status_code, 404)
        self.assertEqual(
            self.client_b.patch(f"/api/goals/{goal_a_id}/status", json={"status": "paused"}).status_code,
            404,
        )
        self.assertEqual(
            self.client_b.patch(
                f"/api/goals/{goal_a_id}/steps/{step_a_id}",
                json={"status": "completed"},
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client_b.post(
                f"/api/goals/{goal_a_id}/steps/{step_a_id}/execute",
                json={"approved": True},
            ).status_code,
            404,
        )

        # User B cannot link User A's task when creating a goal or updating a step
        bad_create = self.client_b.post(
            "/api/goals",
            json={
                "title": "User B Goal",
                "steps": [{"title": "Steal task", "linked_task_id": task_a["id"]}],
            },
        )
        self.assertEqual(bad_create.status_code, 404)

        goal_b = self.client_b.post(
            "/api/goals",
            json={"title": "User B Own Goal", "steps": [{"title": "Own step"}]},
        ).json()
        bad_link = self.client_b.patch(
            f"/api/goals/{goal_b['id']}/steps/{goal_b['steps'][0]['id']}",
            json={"linked_task_id": task_a["id"]},
        )
        self.assertEqual(bad_link.status_code, 404)

    def test_reminders_filters_idempotency_and_crud_tenant_isolation(self) -> None:
        # User A creates an overdue reminder and an upcoming reminder with idempotency_key
        rem_a1 = self.client_a.post(
            "/api/reminders",
            json={
                "title": "User A Overdue",
                "remind_at": "2026-12-26T08:00:00Z",
                "timezone": "UTC",
                "idempotency_key": "shared-idem-key",
            },
        )
        self.assertEqual(rem_a1.status_code, 201)
        rem_a1_id = rem_a1.json()["id"]

        rem_a2 = self.client_a.post(
            "/api/reminders",
            json={
                "title": "User A Upcoming",
                "remind_at": "2026-12-28T08:00:00Z",
                "timezone": "UTC",
            },
        )
        self.assertEqual(rem_a2.status_code, 201)

        now_param = "2026-12-26T12:00:00Z"
        # User B sees empty lists for all reminder filter endpoints
        self.assertEqual(self.client_b.get("/api/reminders").json(), [])
        self.assertEqual(self.client_b.get(f"/api/reminders/upcoming?now_utc={now_param}").json(), [])
        self.assertEqual(self.client_b.get(f"/api/reminders/overdue?now_utc={now_param}").json(), [])
        self.assertEqual(self.client_b.get(f"/api/reminders/due?now_utc={now_param}").json(), [])

        # User B reusing the same idempotency_key creates User B's own reminder (never returns User A's)
        rem_b = self.client_b.post(
            "/api/reminders",
            json={
                "title": "User B Own Reminder",
                "remind_at": "2026-12-26T09:00:00Z",
                "timezone": "UTC",
                "idempotency_key": "shared-idem-key",
            },
        )
        self.assertEqual(rem_b.status_code, 201)
        self.assertNotEqual(rem_b.json()["id"], rem_a1_id)
        self.assertEqual(rem_b.json()["title"], "User B Own Reminder")

        # User B cannot read, update, complete, dismiss, or delete User A's reminder
        self.assertEqual(self.client_b.get(f"/api/reminders/{rem_a1_id}").status_code, 404)
        self.assertEqual(
            self.client_b.patch(f"/api/reminders/{rem_a1_id}", json={"title": "Hacked"}).status_code,
            404,
        )
        self.assertEqual(self.client_b.post(f"/api/reminders/{rem_a1_id}/complete").status_code, 404)
        self.assertEqual(self.client_b.post(f"/api/reminders/{rem_a1_id}/dismiss").status_code, 404)
        self.assertEqual(self.client_b.delete(f"/api/reminders/{rem_a1_id}").status_code, 404)

        # User A still has both of their reminders untouched
        list_a = self.client_a.get("/api/reminders").json()
        self.assertEqual(len(list_a), 2)


if __name__ == "__main__":
    unittest.main()
