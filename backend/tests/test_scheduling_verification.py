import os
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from backend.app import db
from backend.app.schemas import (
    CalendarEventCreate,
    SmartScheduleInterpretation,
    SmartScheduleRequest,
)
from backend.app.services import auth_service, calendar_service, scheduling_service


PERIOD_EXPECTATIONS: dict[str, tuple[time, time]] = {
    "early_morning": (time(6, 0), time(9, 0)),
    "morning": (time(8, 0), time(12, 0)),
    "afternoon": (time(12, 0), time(17, 0)),
    "evening": (time(17, 0), time(21, 0)),
    "night": (time(20, 0), time(23, 59)),
    "flexible": (time(8, 0), time(20, 0)),
}


class SchedulingVerificationTests(unittest.TestCase):
    """Verification suite for Step 12.7 smart scheduling constraints."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_path = db.DB_PATH
        db.DB_PATH = Path(self._tmpdir.name) / "test_doit_ai.db"
        db.init_db()
        self._orig_session_secret = os.environ.get("DOIT_SESSION_SECRET")
        os.environ["DOIT_SESSION_SECRET"] = "test-scheduling-secret-32-chars-min"
        user, _token = auth_service.register_user(
            email="sched-test@example.com",
            password="SchedTestPass123!",
            display_name="Sched Test",
        )
        self._user_id = int(user["id"])

    def tearDown(self) -> None:
        if self._orig_session_secret is None:
            os.environ.pop("DOIT_SESSION_SECRET", None)
        else:
            os.environ["DOIT_SESSION_SECRET"] = self._orig_session_secret
        db.DB_PATH = self._orig_db_path
        self._tmpdir.cleanup()

    def _create_busy_event(self, title: str, start_iso: str, end_iso: str) -> None:
        calendar_service.create_event(
            CalendarEventCreate(
                title=title,
                start_datetime=start_iso,
                end_datetime=end_iso,
                all_day=False,
            ),
            user_id=self._user_id,
        )

    def test_all_configured_periods_and_full_duration_bounds(self) -> None:
        """All 6 periods clamp to configured bounds and every slot + duration fits inside."""
        ist = timezone(timedelta(hours=5, minutes=30))
        local_now = "2026-12-25T05:00:00+05:30"
        target_date = datetime(2026, 12, 26, tzinfo=ist).date()

        for period, (expected_start_t, expected_end_t) in PERIOD_EXPECTATIONS.items():
            with self.subTest(period=period):
                # Deliberately return a full-day raw range to verify deterministic clamping.
                mocked_interp = SmartScheduleInterpretation(
                    needs_clarification=False,
                    title=f"{period} sync",
                    time_period=period,  # type: ignore[arg-type]
                    range_start=datetime.combine(
                        target_date, time(0, 0), tzinfo=ist
                    ).isoformat(),
                    range_end=datetime.combine(
                        target_date, time(23, 59), tzinfo=ist
                    ).isoformat(),
                    duration_minutes=60,
                    constraints_summary=f"Period {period}",
                )
                with patch.object(
                    scheduling_service,
                    "interpret_scheduling_request",
                    return_value=mocked_interp,
                ):
                    resp = scheduling_service.suggest_schedule(
                        SmartScheduleRequest(
                            request=f"Schedule a 1 hour {period} sync tomorrow",
                            local_now=local_now,
                        ),
                        user_id=self._user_id,
                    )

                expected_start_utc = datetime.combine(
                    target_date, expected_start_t, tzinfo=ist
                ).astimezone(timezone.utc)
                expected_end_utc = datetime.combine(
                    target_date, expected_end_t, tzinfo=ist
                ).astimezone(timezone.utc)

                self.assertFalse(resp.needs_clarification)
                self.assertEqual(
                    datetime.fromisoformat(resp.range_start), expected_start_utc
                )
                self.assertEqual(
                    datetime.fromisoformat(resp.range_end), expected_end_utc
                )
                self.assertGreaterEqual(len(resp.suggested_slots), 1)

                for slot in resp.suggested_slots:
                    s_start = datetime.fromisoformat(slot.start_datetime)
                    s_end = datetime.fromisoformat(slot.end_datetime)
                    self.assertEqual(s_end - s_start, timedelta(minutes=60))
                    self.assertGreaterEqual(s_start, expected_start_utc)
                    self.assertLessEqual(s_end, expected_end_utc)

    def test_timezone_conversion_multiple_offsets(self) -> None:
        """Timezone conversion works accurately for +05:30, -05:00, and +00:00."""
        offsets = [
            ("IST +05:30", timezone(timedelta(hours=5, minutes=30)), "+05:30"),
            ("EST -05:00", timezone(timedelta(hours=-5)), "-05:00"),
            ("UTC +00:00", timezone.utc, "+00:00"),
        ]
        for label, tz, offset_str in offsets:
            with self.subTest(timezone=label):
                local_now = f"2026-12-26T07:00:00{offset_str}"
                mocked_interp = SmartScheduleInterpretation(
                    needs_clarification=False,
                    title="Design Review",
                    time_period="morning",
                    range_start=f"2026-12-26T08:00:00{offset_str}",
                    range_end=f"2026-12-26T12:00:00{offset_str}",
                    duration_minutes=45,
                )
                with patch.object(
                    scheduling_service,
                    "interpret_scheduling_request",
                    return_value=mocked_interp,
                ):
                    resp = scheduling_service.suggest_schedule(
                        SmartScheduleRequest(
                            request="Schedule a 45 minute design review this morning",
                            local_now=local_now,
                        ),
                        user_id=self._user_id,
                    )

                expected_start_utc = datetime(2026, 12, 26, 8, 0, tzinfo=tz).astimezone(
                    timezone.utc
                )
                expected_end_utc = datetime(2026, 12, 26, 12, 0, tzinfo=tz).astimezone(
                    timezone.utc
                )
                self.assertEqual(
                    datetime.fromisoformat(resp.range_start), expected_start_utc
                )
                self.assertEqual(
                    datetime.fromisoformat(resp.range_end), expected_end_utc
                )
                self.assertEqual(len(resp.suggested_slots), 1)
                slot = resp.suggested_slots[0]
                slot_start = datetime.fromisoformat(slot.start_datetime)
                slot_end = datetime.fromisoformat(slot.end_datetime)
                self.assertEqual(slot_start, expected_start_utc)
                self.assertEqual(slot_end - slot_start, timedelta(minutes=45))
                self.assertEqual(slot_start.astimezone(tz).hour, 8)
                self.assertEqual(slot_start.astimezone(tz).minute, 0)

    def test_past_time_window_returns_no_suggestions(self) -> None:
        """A request whose requested window has already passed returns empty slots."""
        local_now = "2026-12-25T14:00:00+05:30"
        mocked_interp = SmartScheduleInterpretation(
            needs_clarification=False,
            title="Past Morning Standup",
            time_period="morning",
            range_start="2026-12-25T08:00:00+05:30",
            range_end="2026-12-25T12:00:00+05:30",
            duration_minutes=30,
        )
        with patch.object(
            scheduling_service,
            "interpret_scheduling_request",
            return_value=mocked_interp,
        ):
            resp = scheduling_service.suggest_schedule(
                SmartScheduleRequest(
                    request="Schedule a 30 min standup this morning",
                    local_now=local_now,
                ),
                user_id=self._user_id,
            )

        self.assertFalse(resp.needs_clarification)
        self.assertEqual(resp.suggested_slots, [])

    def test_blocked_windows_never_produce_out_of_period_suggestions(self) -> None:
        """Fully or partially blocked periods never leak suggestions outside the period."""
        ist = timezone(timedelta(hours=5, minutes=30))
        local_now = "2026-12-25T07:00:00+05:30"

        # Block the entire afternoon (12:00-17:00 +05:30) while morning/evening are free.
        self._create_busy_event(
            "Afternoon Block",
            "2026-12-26T12:00:00+05:30",
            "2026-12-26T17:00:00+05:30",
        )

        mocked_interp = SmartScheduleInterpretation(
            needs_clarification=False,
            title="Blocked Afternoon Meeting",
            time_period="afternoon",
            range_start="2026-12-26T12:00:00+05:30",
            range_end="2026-12-26T17:00:00+05:30",
            duration_minutes=60,
        )
        with patch.object(
            scheduling_service,
            "interpret_scheduling_request",
            return_value=mocked_interp,
        ):
            resp_blocked = scheduling_service.suggest_schedule(
                SmartScheduleRequest(
                    request="Schedule a 1 hour meeting tomorrow afternoon",
                    local_now=local_now,
                ),
                user_id=self._user_id,
            )
        self.assertEqual(resp_blocked.suggested_slots, [])

        # Block 20:00-23:10 in night (20:00-23:59): only 49 minutes remain, < 60 min duration.
        self._create_busy_event(
            "Late Dinner",
            "2026-12-26T20:00:00+05:30",
            "2026-12-26T23:10:00+05:30",
        )
        mocked_night = SmartScheduleInterpretation(
            needs_clarification=False,
            title="Late Call",
            time_period="night",
            range_start="2026-12-26T20:00:00+05:30",
            range_end="2026-12-26T23:59:00+05:30",
            duration_minutes=60,
        )
        with patch.object(
            scheduling_service,
            "interpret_scheduling_request",
            return_value=mocked_night,
        ):
            resp_night_insufficient = scheduling_service.suggest_schedule(
                SmartScheduleRequest(
                    request="Schedule a 1 hour call tomorrow night",
                    local_now=local_now,
                ),
                user_id=self._user_id,
            )
        self.assertEqual(resp_night_insufficient.suggested_slots, [])

        # Verify a 30-minute call DOES fit inside 23:10-23:59 and stays <= 23:59 +05:30.
        mocked_night_30 = SmartScheduleInterpretation(
            needs_clarification=False,
            title="Quick Late Call",
            time_period="night",
            range_start="2026-12-26T20:00:00+05:30",
            range_end="2026-12-26T23:59:00+05:30",
            duration_minutes=30,
        )
        with patch.object(
            scheduling_service,
            "interpret_scheduling_request",
            return_value=mocked_night_30,
        ):
            resp_night_30 = scheduling_service.suggest_schedule(
                SmartScheduleRequest(
                    request="Schedule a 30 min call tomorrow night",
                    local_now=local_now,
                ),
                user_id=self._user_id,
            )
        self.assertEqual(len(resp_night_30.suggested_slots), 1)
        slot = resp_night_30.suggested_slots[0]
        s_start = datetime.fromisoformat(slot.start_datetime).astimezone(ist)
        s_end = datetime.fromisoformat(slot.end_datetime).astimezone(ist)
        self.assertEqual(s_start, datetime(2026, 12, 26, 23, 10, tzinfo=ist))
        self.assertEqual(s_end, datetime(2026, 12, 26, 23, 40, tzinfo=ist))
        self.assertLessEqual(s_end, datetime(2026, 12, 26, 23, 59, tzinfo=ist))


if __name__ == "__main__":
    unittest.main()
