from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend.tests.auth_test_helper import authenticate_client

from backend.app import db, main


class ConversationalMemoryCaptureTests(unittest.TestCase):
    """Tests for Step 18.1B Conversational Memory Capture & Confirmation."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmpdir.name) / "test_mem_capture.db"
        db.init_db()
        self.client = authenticate_client(TestClient(main.app))

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmpdir.cleanup()

    def test_explicit_multilingual_memory_capture_and_dedup(self) -> None:
        cases = [
            ("Remember that I prefer short answers.", "en-IN", "I prefer short answers"),
            ("Save this: my project is ResumeMatch AI.", "en-IN", "my project is ResumeMatch AI"),
            ("याद रखना कि मुझे छोटे जवाब पसंद हैं।", "hi-IN", "मुझे छोटे जवाब पसंद हैं।"),
            ("लक्षात ठेव, मला सकाळी reminders आवडतात.", "mr-IN", "मला सकाळी reminders आवडतात"),
            ("yaad rakhna ki mujhe Hinglish mein notes chahiye.", "hi-IN", "mujhe Hinglish mein notes chahiye"),
        ]
        for instruction, expected_lang, expected_substr in cases:
            with self.subTest(instruction=instruction):
                r = self.client.post(
                    "/api/memories/capture",
                    json={"instruction": instruction},
                )
                self.assertEqual(r.status_code, 200)
                data = r.json()
                self.assertEqual(data["action"], "saved")
                self.assertEqual(data["memory"]["language"], expected_lang)
                self.assertIn(expected_substr, data["memory"]["content"])

        initial_count = len(self.client.get("/api/memories").json())
        # Duplicate explicit request does not create a second record
        r_dup = self.client.post(
            "/api/memories/capture",
            json={"instruction": "Remember that I prefer short answers."},
        )
        self.assertEqual(r_dup.status_code, 200)
        self.assertEqual(len(self.client.get("/api/memories").json()), initial_count)

    def test_inferred_suggestion_confirm_decline_and_restart_persistence(self) -> None:
        # Inferred memory must NOT save automatically
        r_inf = self.client.post(
            "/api/memories/capture",
            json={"instruction": "I prefer morning reminders."},
        )
        self.assertEqual(r_inf.status_code, 200)
        body = r_inf.json()
        self.assertEqual(body["action"], "suggest_confirm")
        self.assertIsNotNone(body["suggested_memory"])
        self.assertEqual(self.client.get("/api/memories").json(), [])

        # Confirm -> saved
        r_ok = self.client.post(
            "/api/memories/capture/confirm",
            json={
                "accepted": True,
                "memory": body["suggested_memory"],
                "suggestion_key": body["suggestion_key"],
            },
        )
        self.assertEqual(r_ok.status_code, 200)
        self.assertEqual(r_ok.json()["action"], "saved")
        self.assertEqual(len(self.client.get("/api/memories").json()), 1)

        # Second inferred memory declined -> never saved, and not re-suggested
        r_inf2 = self.client.post(
            "/api/memories/capture",
            json={"instruction": "My current project is SecretDemo."},
        )
        self.assertEqual(r_inf2.json()["action"], "suggest_confirm")
        r_no = self.client.post(
            "/api/memories/capture/confirm",
            json={
                "accepted": False,
                "memory": r_inf2.json()["suggested_memory"],
                "suggestion_key": r_inf2.json()["suggestion_key"],
            },
        )
        self.assertEqual(r_no.status_code, 200)
        self.assertEqual(len(self.client.get("/api/memories").json()), 1)

        # Simulate backend restart with a fresh TestClient against same DB
        fresh_client = authenticate_client(TestClient(main.app))
        r_repeat = fresh_client.post(
            "/api/memories/capture",
            json={"instruction": "My current project is SecretDemo."},
        )
        self.assertEqual(r_repeat.json()["action"], "none")
        self.assertEqual(len(fresh_client.get("/api/memories").json()), 1)

    def test_memory_correction_deletion_secret_rejection_and_normal_passthrough(self) -> None:
        # Secret rejected
        r_sec = self.client.post(
            "/api/memories/capture",
            json={"instruction": "Remember that my key is sk_test_1234567890abcdef"},
        )
        self.assertEqual(r_sec.json()["action"], "rejected")
        self.assertEqual(self.client.get("/api/memories").json(), [])

        # Create memory to edit and delete
        self.client.post(
            "/api/memories/capture",
            json={"instruction": "Remember that my preferred response style is short."},
        )
        self.client.post(
            "/api/memories/capture",
            json={"instruction": "Remember that I like morning reminder timing."},
        )

        # Correction
        r_upd = self.client.post(
            "/api/memories/capture",
            json={"instruction": "Change my preferred response style to detailed."},
        )
        self.assertEqual(r_upd.json()["action"], "updated")
        self.assertIn("detailed", r_upd.json()["memory"]["content"])

        # Deletion
        r_del = self.client.post(
            "/api/memories/capture",
            json={"instruction": "Forget my morning reminder timing."},
        )
        self.assertEqual(r_del.json()["action"], "deleted")
        self.assertEqual(len(self.client.get("/api/memories").json()), 1)

        # Normal workflow instruction passes through with action="none"
        r_norm = self.client.post(
            "/api/memories/capture",
            json={"instruction": "Research FastAPI and create a document."},
        )
        self.assertEqual(r_norm.json()["action"], "none")


if __name__ == "__main__":
    unittest.main()
