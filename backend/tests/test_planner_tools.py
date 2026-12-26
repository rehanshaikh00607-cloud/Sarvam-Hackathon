import unittest
from unittest.mock import patch

from pydantic import ValidationError

from backend.app.schemas import PlanStep
from backend.app.services import sarvam_service
from backend.app.services.sarvam_service import SarvamUpstreamError


class PlannerToolsTests(unittest.TestCase):
    """Verify supported planner tools and rejection of unsupported reminders."""

    def test_supported_tools_accepted(self) -> None:
        for tool in ("tasks", "documents", "email", "research", "calendar", "none"):
            with self.subTest(tool=tool):
                step = PlanStep(
                    title="Step",
                    description="Do step",
                    tool=tool,  # type: ignore[arg-type]
                    requires_approval=tool != "none",
                )
                self.assertEqual(step.tool, tool)

    def test_reminders_tool_rejected_by_schema_and_generate_plan(self) -> None:
        with self.assertRaises(ValidationError):
            PlanStep(
                title="Set reminder",
                description="Remind me at 5pm",
                tool="reminders",  # type: ignore[arg-type]
                requires_approval=True,
            )

        fake_payload = {
            "summary": "Test plan",
            "steps": [
                {
                    "title": "Set reminder",
                    "description": "Remind me at 5pm",
                    "tool": "reminders",
                    "requires_approval": True,
                }
            ],
        }
        with patch.object(
            sarvam_service, "_call_sarvam_json", return_value=fake_payload
        ):
            with self.assertRaises(SarvamUpstreamError):
                sarvam_service.generate_plan("Remind me to call Alex at 5pm")


if __name__ == "__main__":
    unittest.main()
