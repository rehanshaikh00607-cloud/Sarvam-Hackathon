import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from backend.tests.auth_test_helper import authenticate_client
from sarvamai.core.api_error import ApiError

from backend.app import db, main
from backend.app.services import sarvam_service
from backend.app.services.sarvam_service import (
    PLANNER_USER_ERROR,
    SarvamUpstreamError,
)


def _mock_completion(content: str | None) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
    )


VALID_PLAN_DICT = {
    "summary": "Create a task and schedule a meeting.",
    "steps": [
        {
            "title": "Finalize API specs",
            "description": "Write and review the API specification.",
            "tool": "tasks",
            "requires_approval": True,
        }
    ],
}
VALID_PLAN_JSON = json.dumps(VALID_PLAN_DICT)


class PlannerReliabilityTests(unittest.TestCase):
    """Automated tests for bounded planner retries, validation, and safe errors."""

    def setUp(self) -> None:
        self._sleep_patch = patch("backend.app.services.sarvam_service.time.sleep")
        self._sleep_patch.start()

    def tearDown(self) -> None:
        self._sleep_patch.stop()

    def _run_with_completions(self, side_effect: list[object]) -> tuple[MagicMock, object]:
        mock_client = MagicMock()
        mock_client.chat.completions.side_effect = side_effect
        with patch.object(
            sarvam_service, "get_sarvam_client", return_value=mock_client
        ):
            result = sarvam_service.generate_plan("Plan my work")
        return mock_client, result

    def test_valid_response_succeeds_on_first_attempt(self) -> None:
        mock_client, plan = self._run_with_completions(
            [_mock_completion(VALID_PLAN_JSON)]
        )
        self.assertEqual(mock_client.chat.completions.call_count, 1)
        self.assertEqual(plan.summary, VALID_PLAN_DICT["summary"])
        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool, "tasks")

    def test_malformed_json_triggers_one_retry_and_succeeds(self) -> None:
        mock_client, plan = self._run_with_completions(
            [_mock_completion("{not valid json"), _mock_completion(VALID_PLAN_JSON)]
        )
        self.assertEqual(mock_client.chat.completions.call_count, 2)
        self.assertEqual(len(plan.steps), 1)

    def test_two_malformed_responses_return_clean_error(self) -> None:
        mock_client = MagicMock()
        mock_client.chat.completions.side_effect = [
            _mock_completion("{bad1"),
            _mock_completion("{bad2"),
        ]
        with patch.object(
            sarvam_service, "get_sarvam_client", return_value=mock_client
        ):
            with self.assertRaises(SarvamUpstreamError) as ctx:
                sarvam_service.generate_plan("Plan my work")
        self.assertEqual(mock_client.chat.completions.call_count, 2)
        self.assertEqual(str(ctx.exception), PLANNER_USER_ERROR)

    def test_empty_response_triggers_retry_and_succeeds(self) -> None:
        mock_client, plan = self._run_with_completions(
            [_mock_completion("   "), _mock_completion(VALID_PLAN_JSON)]
        )
        self.assertEqual(mock_client.chat.completions.call_count, 2)
        self.assertEqual(len(plan.steps), 1)

    def test_truncated_response_triggers_retry_and_succeeds(self) -> None:
        truncated = '{"summary": "Partial", "steps": [{"title": "Step 1"'
        mock_client, plan = self._run_with_completions(
            [_mock_completion(truncated), _mock_completion(VALID_PLAN_JSON)]
        )
        self.assertEqual(mock_client.chat.completions.call_count, 2)
        self.assertEqual(len(plan.steps), 1)

    def test_temporary_network_failure_followed_by_success(self) -> None:
        mock_client, plan = self._run_with_completions(
            [TimeoutError("timed out"), _mock_completion(VALID_PLAN_JSON)]
        )
        self.assertEqual(mock_client.chat.completions.call_count, 2)
        self.assertEqual(len(plan.steps), 1)

    def test_two_transient_failures_return_clean_error(self) -> None:
        mock_client = MagicMock()
        mock_client.chat.completions.side_effect = [
            ConnectionError("reset"),
            TimeoutError("timed out"),
        ]
        with patch.object(
            sarvam_service, "get_sarvam_client", return_value=mock_client
        ):
            with self.assertRaises(SarvamUpstreamError) as ctx:
                sarvam_service.generate_plan("Plan my work")
        self.assertEqual(mock_client.chat.completions.call_count, 2)
        self.assertEqual(str(ctx.exception), PLANNER_USER_ERROR)

    def test_auth_failure_is_not_retried(self) -> None:
        mock_client = MagicMock()
        mock_client.chat.completions.side_effect = ApiError(
            status_code=401, body={"message": "invalid api key sk_secret"}
        )
        with patch.object(
            sarvam_service, "get_sarvam_client", return_value=mock_client
        ):
            with self.assertRaises(SarvamUpstreamError) as ctx:
                sarvam_service.generate_plan("Plan my work")
        self.assertEqual(mock_client.chat.completions.call_count, 1)
        self.assertEqual(str(ctx.exception), PLANNER_USER_ERROR)
        self.assertNotIn("sk_secret", str(ctx.exception))

    def test_invalid_user_input_is_not_retried(self) -> None:
        mock_client = MagicMock()
        with patch.object(
            sarvam_service, "get_sarvam_client", return_value=mock_client
        ):
            with self.assertRaises(ValueError):
                sarvam_service.generate_plan("   ")
        self.assertEqual(mock_client.chat.completions.call_count, 0)

        client = authenticate_client(TestClient(main.app))
        with patch.object(
            sarvam_service, "get_sarvam_client", return_value=mock_client
        ):
            resp = client.post("/api/agent/plan", json={"request": "   "})
        self.assertEqual(resp.status_code, 422)
        self.assertEqual(mock_client.chat.completions.call_count, 0)

    def test_invalid_planner_fields_rejected_without_retry(self) -> None:
        invalid_payload = json.dumps({"summary": "Missing steps", "steps": []})
        mock_client = MagicMock()
        mock_client.chat.completions.return_value = _mock_completion(invalid_payload)
        with patch.object(
            sarvam_service, "get_sarvam_client", return_value=mock_client
        ):
            with self.assertRaises(SarvamUpstreamError) as ctx:
                sarvam_service.generate_plan("Plan my work")
        self.assertEqual(mock_client.chat.completions.call_count, 1)
        self.assertEqual(str(ctx.exception), PLANNER_USER_ERROR)

    def test_no_fabricated_plan_after_failure_and_approval_creates_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            orig = db.DB_PATH
            db.DB_PATH = Path(tmp) / "planner_rel.db"
            db.init_db()
            try:
                client = authenticate_client(TestClient(main.app))
                mock_client = MagicMock()
                mock_client.chat.completions.side_effect = [
                    _mock_completion("{bad"),
                    _mock_completion("{bad"),
                ]
                with patch.object(
                    sarvam_service, "get_sarvam_client", return_value=mock_client
                ):
                    fail_resp = client.post(
                        "/api/agent/plan", json={"request": "Plan my work"}
                    )
                self.assertEqual(fail_resp.status_code, 502)
                self.assertEqual(fail_resp.json(), {"detail": PLANNER_USER_ERROR})
                self.assertEqual(client.get("/api/tasks").json(), [])

                unapproved_resp = client.post(
                    "/api/agent/execute",
                    json={
                        "approved": False,
                        "title": "Unapproved task",
                        "priority": "normal",
                    },
                )
                self.assertEqual(unapproved_resp.status_code, 422)

                exec_resp = client.post(
                    "/api/agent/execute",
                    json={
                        "approved": True,
                        "title": "Approved task",
                        "description": "Created only after explicit approval",
                        "priority": "normal",
                    },
                )
                self.assertEqual(exec_resp.status_code, 201)
                body = exec_resp.json()
                self.assertEqual(body["status"], "executed")
                self.assertEqual(body["tool"], "tasks")
                self.assertEqual(body["task"]["title"], "Approved task")
                self.assertEqual(len(client.get("/api/tasks").json()), 1)
            finally:
                db.DB_PATH = orig


if __name__ == "__main__":
    unittest.main()
