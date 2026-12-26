from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.tests.auth_test_helper import authenticate_client

from backend.app import db, main
from backend.app.schemas import (
    DocumentGenerateResponse,
    EmailGenerateResponse,
    MissionPlanResponse,
    ResearchSource,
    ResearchSynthesis,
    VoiceTranscribeResponse,
)
from backend.app.services import research_service, sarvam_service, voice_service


class MissionModeTests(unittest.TestCase):
    """Tests for Flagship Mission Mode across all 8 phases."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmpdir.name) / "test_missions.db"
        db.init_db()
        self.client = authenticate_client(TestClient(main.app))

    def tearDown(self) -> None:
        db.DB_PATH = self._orig_db_path
        self._tmpdir.cleanup()

    def test_planning_clarification_unsupported_tool_and_draft_editing(self) -> None:
        # 1. Ambiguous mission returns clarification without persisting
        clarify_plan = MissionPlanResponse(
            needs_clarification=True,
            clarification_question="What is your target audience size and sponsor email?",
            detected_language="en-IN",
            title="College AI Hackathon",
            priority="high",
            steps=[],
        )
        with patch.object(
            sarvam_service, "generate_mission_plan", return_value=clarify_plan
        ):
            r_clar = self.client.post(
                "/api/missions/plan",
                json={
                    "objective": "Help me organize an AI hackathon at my college in 15 days",
                    "local_now": "2026-12-26T10:00:00+05:30",
                },
            )
        self.assertEqual(r_clar.status_code, 200)
        self.assertTrue(r_clar.json()["needs_clarification"])
        self.assertEqual(self.client.get("/api/missions").json(), [])

        # 2. Unsupported tool (send_email) rejected by schema/service
        with patch.object(
            sarvam_service,
            "_call_sarvam_json",
            return_value={
                "needs_clarification": False,
                "title": "Bad Mission",
                "steps": [
                    {
                        "step_number": 1,
                        "title": "Send",
                        "description": "Send email",
                        "tool_name": "send_email",
                        "inputs": {},
                        "depends_on": [],
                    }
                ],
            },
        ):
            r_bad = self.client.post(
                "/api/missions/plan",
                json={"objective": "Send email automatically"},
            )
        self.assertEqual(r_bad.status_code, 502)

        # 3. Create draft mission, edit step title/description before launching
        r_create = self.client.post(
            "/api/missions",
            json={
                "objective": "Organize AI hackathon",
                "title": "College AI Hackathon",
                "priority": "high",
                "deadline": "2027-01-10T18:00:00+05:30",
                "steps": [
                    {
                        "step_number": 1,
                        "title": "Initial step title",
                        "description": "Initial description",
                        "tool_name": "create_task",
                        "inputs": {"title": "Book auditorium", "priority": "high"},
                        "depends_on": [],
                        "requires_approval": True,
                    }
                ],
                "auto_start": False,
            },
        )
        self.assertEqual(r_create.status_code, 201)
        m = r_create.json()
        self.assertEqual(m["status"], "draft")
        step_id = m["steps"][0]["id"]

        r_edit = self.client.patch(
            f"/api/missions/{m['id']}/steps/{step_id}",
            json={"title": "Edited step title"},
        )
        self.assertEqual(r_edit.status_code, 200)
        self.assertEqual(r_edit.json()["steps"][0]["title"], "Edited step title")

    def test_hackathon_e2e_cross_workspace_linking_failure_recovery_and_report(self) -> None:
        # Realistic end-to-end "AI hackathon in 15 days" mission spanning:
        # 1. web_research (auto)
        # 2. create_document (approval)
        # 3. create_task (approval)
        # 4. draft_email (approval - never sends)
        # 5. create_reminder (approval, timezone +05:30)
        sources = [
            ResearchSource(
                title="Hackathon Organizer Guide",
                url="https://example.org/hackathon-guide",
                domain="example.org",
                snippet="Checklist for university AI hackathons.",
            )
        ]
        synth = ResearchSynthesis(
            summary="Key steps include venue booking, sponsors, and judging rubric.",
            findings=[],
            conclusion="Start outreach 2 weeks ahead.",
            uncertainty_notes=[],
        )
        doc_gen = DocumentGenerateResponse(
            title="College AI Hackathon Proposal",
            content="# Proposal\n\n15-day execution plan.",
            document_type="document",
        )
        email_gen = EmailGenerateResponse(
            recipient="sponsors@example.com",
            cc=None,
            subject="Sponsorship Invitation: College AI Hackathon",
            body="We invite you to sponsor our upcoming AI hackathon.",
        )

        r_create = self.client.post(
            "/api/missions",
            json={
                "objective": "Help me organize an AI hackathon at my college in 15 days.",
                "title": "College AI Hackathon (15 Days)",
                "priority": "high",
                "deadline": "2027-01-10T18:00:00+05:30",
                "steps": [
                    {
                        "step_number": 1,
                        "title": "Research hackathon checklist",
                        "description": "Gather AI hackathon planning best practices",
                        "tool_name": "web_research",
                        "inputs": {"query": "college AI hackathon checklist", "max_results": 3},
                        "depends_on": [],
                        "requires_approval": False,
                    },
                    {
                        "step_number": 2,
                        "title": "Generate event proposal",
                        "description": "Create proposal document from research",
                        "tool_name": "create_document",
                        "inputs": {
                            "instruction": "Create AI hackathon proposal",
                            "document_type": "document",
                            "use_prior_research": True,
                        },
                        "depends_on": [1],
                        "requires_approval": True,
                    },
                    {
                        "step_number": 3,
                        "title": "Create preparation task",
                        "description": "Add venue booking task",
                        "tool_name": "create_task",
                        "inputs": {"title": "Confirm college auditorium", "priority": "high"},
                        "depends_on": [2],
                        "requires_approval": True,
                    },
                    {
                        "step_number": 4,
                        "title": "Draft sponsor outreach email",
                        "description": "Prepare sponsor email draft",
                        "tool_name": "draft_email",
                        "inputs": {
                            "recipient": "sponsors@example.com",
                            "purpose": "Invite sponsor for College AI Hackathon",
                            "use_prior_research": True,
                        },
                        "depends_on": [2],
                        "requires_approval": True,
                    },
                    {
                        "step_number": 5,
                        "title": "Set sponsor follow-up reminder",
                        "description": "Remind in +05:30 timezone",
                        "tool_name": "create_reminder",
                        "inputs": {
                            "title": "Follow up with sponsors",
                            "remind_at": "2027-01-02T09:00:00+05:30",
                            "timezone": "Asia/Kolkata",
                        },
                        "depends_on": [4],
                        "requires_approval": True,
                    },
                ],
                "auto_start": False,
            },
        )
        self.assertEqual(r_create.status_code, 201)
        mission_id = r_create.json()["id"]

        # Simulate a safe transient failure on step 1 (web_research) on first launch
        failing_provider = type(
            "FailProvider",
            (),
            {
                "search": staticmethod(
                    lambda *a, **kw: (_ for _ in ()).throw(
                        research_service.SearchProviderError("Simulated transient search outage")
                    )
                )
            },
        )()
        with patch.object(
            research_service,
            "get_search_provider",
            return_value=failing_provider,
        ):
            r_start = self.client.post(f"/api/missions/{mission_id}/start")
        self.assertEqual(r_start.status_code, 200)
        m_fail = r_start.json()
        self.assertEqual(m_fail["status"], "failed")
        self.assertEqual(m_fail["steps"][0]["status"], "failed")
        self.assertEqual(m_fail["progress_percent"], 0)
        step1_id = m_fail["steps"][0]["id"]

        # Recover step 1 via retry; step 1 completes and step 2 pauses for approval
        ok_provider = type(
            "OkProvider",
            (),
            {"search": staticmethod(lambda *a, **kw: sources)},
        )()
        with (
            patch.object(research_service, "get_search_provider", return_value=ok_provider),
            patch.object(research_service, "synthesize_research", return_value=synth),
        ):
            r_retry = self.client.post(f"/api/missions/{mission_id}/steps/{step1_id}/retry")
        self.assertEqual(r_retry.status_code, 200)
        m_after_retry = r_retry.json()
        self.assertEqual(m_after_retry["status"], "awaiting_approval")
        self.assertEqual(m_after_retry["steps"][0]["status"], "completed")
        self.assertEqual(m_after_retry["steps"][0]["linked_resource_type"], "research")
        self.assertIsNotNone(m_after_retry["steps"][0]["linked_resource_id"])
        self.assertEqual(m_after_retry["steps"][1]["status"], "awaiting_approval")

        # Retrying an already-completed step must fail safely without duplicating research
        r_dup_retry = self.client.post(f"/api/missions/{mission_id}/steps/{step1_id}/retry")
        self.assertEqual(r_dup_retry.status_code, 409)
        self.assertEqual(len(self.client.get("/api/research/history").json()), 1)

        # Running the workflow without approving step 2 must NOT execute step 2
        step2_id = m_after_retry["steps"][1]["id"]
        self.client.post(f"/api/workflows/{m_after_retry['linked_workflow_id']}/run")
        self.assertEqual(self.client.get("/api/documents").json(), [])

        # Approve step 2 (create_document), then pause & resume, then approve steps 3, 4, 5
        with patch.object(sarvam_service, "generate_document_draft", return_value=doc_gen):
            r_s2 = self.client.post(
                f"/api/missions/{mission_id}/steps/{step2_id}/approve",
                json={"approved": True},
            )
        self.assertEqual(r_s2.status_code, 200)
        self.assertEqual(r_s2.json()["steps"][1]["linked_resource_type"], "document")

        # Pause blocks step approval until resumed
        self.client.post(f"/api/missions/{mission_id}/pause")
        step3_id = r_s2.json()["steps"][2]["id"]
        r_while_paused = self.client.post(
            f"/api/missions/{mission_id}/steps/{step3_id}/approve",
            json={"approved": True},
        )
        self.assertEqual(r_while_paused.status_code, 409)
        self.client.post(f"/api/missions/{mission_id}/resume")

        # Approve step 3 (create_task)
        r_s3 = self.client.post(
            f"/api/missions/{mission_id}/steps/{step3_id}/approve",
            json={"approved": True},
        )
        self.assertEqual(r_s3.status_code, 200)
        self.assertEqual(r_s3.json()["steps"][2]["linked_resource_type"], "task")

        # Approve step 4 (draft_email - never sends)
        step4_id = r_s3.json()["steps"][3]["id"]
        with patch.object(sarvam_service, "generate_email_draft", return_value=email_gen):
            r_s4 = self.client.post(
                f"/api/missions/{mission_id}/steps/{step4_id}/approve",
                json={"approved": True},
            )
        self.assertEqual(r_s4.status_code, 200)
        self.assertEqual(r_s4.json()["steps"][3]["linked_resource_type"], "email")
        emails = self.client.get("/api/emails").json()
        self.assertEqual(emails[0]["status"], "draft")

        # Approve step 5 (create_reminder) -> mission completes 100% with final_report
        step5_id = r_s4.json()["steps"][4]["id"]
        r_s5 = self.client.post(
            f"/api/missions/{mission_id}/steps/{step5_id}/approve",
            json={"approved": True},
        )
        self.assertEqual(r_s5.status_code, 200)
        done = r_s5.json()
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["completed_steps"], 5)
        self.assertEqual(done["total_steps"], 5)
        self.assertEqual(done["progress_percent"], 100)
        self.assertIsNotNone(done["final_report"])
        self.assertEqual(done["steps"][4]["linked_resource_type"], "reminder")

        # Verify SQLite integrity
        with sqlite3.connect(db.DB_PATH) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check;").fetchall(), [("ok",)])
            self.assertEqual(conn.execute("PRAGMA foreign_key_check;").fetchall(), [])

    def test_voice_to_mission_and_cancellation(self) -> None:
        # Voice transcription -> mission plan -> cancel
        with patch.object(
            voice_service,
            "transcribe_audio",
            return_value=VoiceTranscribeResponse(
                transcript="Create a mission to prepare my exam notes",
                language_code="en-IN",
                detected_language="en-IN",
                provider="sarvam_saaras_v4",
                model="saaras:v4",
                mode="transcribe",
            ),
        ):
            r_stt = self.client.post(
                "/api/voice/transcribe",
                json={
                    "audio_base64": "UklGRg==",
                    "mime_type": "audio/wav",
                    "language_code": "en-IN",
                },
            )
        self.assertEqual(r_stt.status_code, 200)
        transcript = r_stt.json()["transcript"]

        plan = MissionPlanResponse.model_validate(
            {
                "needs_clarification": False,
                "detected_language": "en-IN",
                "title": "Exam Notes Mission",
                "priority": "normal",
                "steps": [
                    {
                        "step_number": 1,
                        "title": "Create exam notes",
                        "description": "Generate exam notes document",
                        "tool_name": "create_document",
                        "inputs": {"instruction": transcript, "document_type": "note"},
                        "depends_on": [],
                        "requires_approval": True,
                    }
                ],
            }
        )
        with patch.object(sarvam_service, "generate_mission_plan", return_value=plan):
            r_plan = self.client.post(
                "/api/missions/plan", json={"objective": transcript}
            )
        self.assertEqual(r_plan.status_code, 200)

        m = self.client.post(
            "/api/missions",
            json={
                "objective": transcript,
                "title": r_plan.json()["title"],
                "steps": r_plan.json()["steps"],
                "auto_start": True,
            },
        ).json()
        self.assertEqual(m["status"], "awaiting_approval")

        r_cancel = self.client.post(f"/api/missions/{m['id']}/cancel")
        self.assertEqual(r_cancel.status_code, 200)
        self.assertEqual(r_cancel.json()["status"], "cancelled")
        self.assertEqual(r_cancel.json()["steps"][0]["status"], "skipped")
        self.assertNotEqual(r_cancel.json()["status"], "completed")

    def test_lifecycle_guards_and_duplicate_start_or_approve_safety(self) -> None:
        m = self.client.post(
            "/api/missions",
            json={
                "objective": "Create one task",
                "title": "Single Task Mission",
                "steps": [
                    {
                        "step_number": 1,
                        "title": "Create task",
                        "description": "Create task",
                        "tool_name": "create_task",
                        "inputs": {"title": "Lifecycle Task", "priority": "normal"},
                        "depends_on": [],
                        "requires_approval": True,
                    }
                ],
                "auto_start": False,
            },
        ).json()
        mid = m["id"]
        sid = m["steps"][0]["id"]

        # Cannot resume a draft mission
        self.assertEqual(self.client.post(f"/api/missions/{mid}/resume").status_code, 409)

        # Duplicate start is idempotent (same linked_workflow_id, 1 workflow total)
        s1 = self.client.post(f"/api/missions/{mid}/start").json()
        s2 = self.client.post(f"/api/missions/{mid}/start").json()
        self.assertEqual(s1["linked_workflow_id"], s2["linked_workflow_id"])
        self.assertEqual(len(self.client.get("/api/workflows").json()), 1)

        # Approve step -> completed; duplicate approve rejected with 409 and 1 task only
        a1 = self.client.post(
            f"/api/missions/{mid}/steps/{sid}/approve", json={"approved": True}
        )
        self.assertEqual(a1.status_code, 200)
        self.assertEqual(a1.json()["status"], "completed")
        self.assertEqual(len(self.client.get("/api/tasks").json()), 1)

        a2 = self.client.post(
            f"/api/missions/{mid}/steps/{sid}/approve", json={"approved": True}
        )
        self.assertEqual(a2.status_code, 409)
        self.assertEqual(len(self.client.get("/api/tasks").json()), 1)

        # Completed mission cannot be cancelled, paused, resumed, or retried
        self.assertEqual(self.client.post(f"/api/missions/{mid}/cancel").status_code, 409)
        self.assertEqual(self.client.post(f"/api/missions/{mid}/pause").status_code, 409)
        self.assertEqual(self.client.post(f"/api/missions/{mid}/resume").status_code, 409)
        self.assertEqual(
            self.client.post(f"/api/missions/{mid}/steps/{sid}/retry").status_code, 409
        )


if __name__ == "__main__":
    unittest.main()
