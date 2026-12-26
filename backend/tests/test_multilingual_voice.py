import base64
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from backend.tests.auth_test_helper import authenticate_client

from backend.app import db, main
from backend.app.schemas import ReminderInterpretModelOutput, WorkflowPlanResponse
from backend.app.services import language_registry, sarvam_service


class MultilingualVoiceTests(unittest.TestCase):
    """Tests for Step 17.4 Multilingual Language Registry, Voice STT/TTS, and Planning."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmpdir.name) / "test_multilingual.db"
        db.init_db()
        self.client = authenticate_client(TestClient(main.app))

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmpdir.cleanup()

    def test_language_capability_registry_and_endpoint(self) -> None:
        resp = self.client.get("/api/languages")
        self.assertEqual(resp.status_code, 200)
        langs = {item["code"]: item for item in resp.json()}

        # Verified Indian + English languages have full voice and text
        for code in ("en-IN", "hi-IN", "mr-IN", "bn-IN", "gu-IN", "ta-IN", "te-IN", "kn-IN", "ml-IN", "pa-IN", "od-IN"):
            self.assertIn(code, langs)
            self.assertTrue(langs[code]["transcription_supported"])
            self.assertTrue(langs[code]["tts_supported"])
            self.assertEqual(langs[code]["availability_status"], "full_voice_and_text")

        # International languages are marked text_only_fallback (never advertise STT/TTS)
        for code in ("fr-FR", "de-DE", "es-ES", "ar-SA", "ja-JP", "zh-CN"):
            self.assertIn(code, langs)
            self.assertFalse(langs[code]["transcription_supported"])
            self.assertFalse(langs[code]["tts_supported"])
            self.assertTrue(langs[code]["text_execution_supported"])
            self.assertEqual(langs[code]["availability_status"], "text_only_fallback")

    def test_stt_autodetect_codemix_and_supported_languages(self) -> None:
        audio_b64 = base64.b64encode(b"RIFFfakewav").decode("ascii")
        cases = [
            ("unknown", "codemix", "hi-IN", "kal subah 9 baje meeting schedule karo"),
            ("en-IN", "transcribe", "en-IN", "Create a task to review docs"),
            ("mr-IN", "transcribe", "mr-IN", "उद्या सकाळी ९ वाजता आठवण करून दे"),
            ("bn-IN", "transcribe", "bn-IN", "আগামীকাল সকাল ৯টায় মনে করিয়ে দিও"),
            ("ta-IN", "transcribe", "ta-IN", "நாளை காலை 9 மணிக்கு நினைவூட்டு"),
            ("gu-IN", "transcribe", "gu-IN", "કાલે સવારે 9 વાગ્યે યાદ અપાવજો"),
        ]
        for req_code, mode, detected_code, transcript in cases:
            with self.subTest(req_code=req_code):
                mock_client = MagicMock()
                mock_client.speech_to_text.transcribe.return_value = SimpleNamespace(
                    transcript=transcript,
                    language_code=detected_code,
                )
                with patch.object(sarvam_service, "get_sarvam_client", return_value=mock_client):
                    resp = self.client.post(
                        "/api/voice/transcribe",
                        json={
                            "audio_base64": audio_b64,
                            "language_code": req_code,
                            "mode": mode,
                        },
                    )
                self.assertEqual(resp.status_code, 200)
                body = resp.json()
                self.assertEqual(body["transcript"], transcript)
                self.assertEqual(body["detected_language_code"], detected_code)
                self.assertEqual(body["model"], "saaras:v4")

        # Unsupported STT language (French) returns clean 422 fallback
        resp_fr = self.client.post(
            "/api/voice/transcribe",
            json={"audio_base64": audio_b64, "language_code": "fr-FR"},
        )
        self.assertEqual(resp_fr.status_code, 422)
        self.assertIn("French", resp_fr.json()["detail"])

    def test_tts_supported_languages_and_unsupported_fallback(self) -> None:
        fake_b64 = base64.b64encode(b"RIFFwavdata").decode("ascii")
        for code in ("en-IN", "hi-IN", "mr-IN", "bn-IN", "ta-IN", "gu-IN"):
            with self.subTest(code=code):
                mock_client = MagicMock()
                mock_client.text_to_speech.convert.return_value = SimpleNamespace(
                    audios=[fake_b64]
                )
                with patch.object(sarvam_service, "get_sarvam_client", return_value=mock_client):
                    resp = self.client.post(
                        "/api/voice/synthesize",
                        json={"text": "Test speech output", "language_code": code},
                    )
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.json()["audio_base64"], fake_b64)
                self.assertEqual(resp.json()["model"], "bulbul:v4-flash")

        # Unsupported TTS language (German) returns clean 422 fallback
        resp_de = self.client.post(
            "/api/voice/synthesize",
            json={"text": "Hallo Welt", "language_code": "de-DE"},
        )
        self.assertEqual(resp_de.status_code, 422)
        self.assertIn("German", resp_de.json()["detail"])

    def test_multilingual_workflow_planning_and_reminder_creation(self) -> None:
        # Test Bengali, Tamil, French, German, and Hinglish code-mixed instructions
        workflow_cases = [
            ("bn-IN", "ফাস্টএপিআই নিয়ে রিসার্চ করে একটি নোট তৈরি করো", "ফাস্টএপিআই নিয়ে রিসার্চ"),
            ("ta-IN", "FastAPI பற்றி ஆராய்ந்து குறிப்பு உருவாக்கு", "FastAPI ஆராய்ச்சி"),
            ("fr-FR", "Créer une tâche pour finaliser la documentation", "Finaliser la documentation"),
            ("de-DE", "Erstelle eine Aufgabe für das Code-Review", "Code-Review durchführen"),
            ("hi-IN", "DOIT, kal ke liye ek task banao: API docs review", "API docs review"),
        ]
        for lang_code, instruction, goal_text in workflow_cases:
            with self.subTest(lang_code=lang_code):
                mocked_plan = WorkflowPlanResponse.model_validate(
                    {
                        "detected_language": lang_code,
                        "goal": goal_text,
                        "steps": [
                            {
                                "step_number": 1,
                                "tool_name": "create_task",
                                "description": goal_text,
                                "inputs": {"title": goal_text, "priority": "normal"},
                                "depends_on": [],
                                "requires_approval": True,
                            }
                        ],
                    }
                )
                with patch.object(
                    sarvam_service, "generate_workflow_plan", return_value=mocked_plan
                ):
                    resp = self.client.post(
                        "/api/agent/workflows/plan",
                        json={"instruction": instruction, "preferred_language": lang_code},
                    )
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.json()["detected_language"], lang_code)
                self.assertEqual(resp.json()["goal"], goal_text)

        # Multilingual reminder creation (Hinglish + Bengali)
        for req_text, title in [
            ("DOIT, kal subah 9 baje project review yaad dilana", "Project review yaad dilana"),
            ("আগামীকাল সকাল ৯টায় প্রজেক্ট রিভিউ মনে করিয়ে দিও", "প্রজেক্ট রিভিউ"),
        ]:
            mocked_rem = ReminderInterpretModelOutput(
                needs_clarification=False,
                is_recurring=False,
                title=title,
                remind_at_local="2026-12-26T09:00:00+05:30",
                timezone="Asia/Kolkata",
            )
            with patch.object(
                sarvam_service, "interpret_reminder_request", return_value=mocked_rem
            ):
                interp = self.client.post(
                    "/api/reminders/interpret",
                    json={
                        "request": req_text,
                        "local_now": "2026-12-25T19:00:00+05:30",
                        "timezone_name": "Asia/Kolkata",
                    },
                ).json()
            self.assertFalse(interp["needs_clarification"])
            self.assertEqual(interp["title"], title)
            created = self.client.post(
                "/api/reminders",
                json={
                    "title": interp["title"],
                    "remind_at": interp["remind_at_utc"],
                    "timezone": interp["timezone"],
                    "source": "ai_interpret",
                },
            )
            self.assertEqual(created.status_code, 201)
            self.assertEqual(created.json()["title"], title)


if __name__ == "__main__":
    unittest.main()
