import unittest
from unittest.mock import patch

from backend.app.schemas import ResearchSource
from backend.app.services import sarvam_service


class ResearchCitationQualityTests(unittest.TestCase):
    """Verify research synthesis citation filtering and unsupported finding handling."""

    def test_hallucinated_urls_stripped_and_valid_urls_preserved(self) -> None:
        sources = [
            ResearchSource(
                title="SQLite WAL",
                url="https://www.sqlite.org/wal.html",
                snippet="WAL allows concurrent reads and writes.",
                domain="www.sqlite.org",
                published_date=None,
            )
        ]
        mocked_payload = {
            "summary": "Summary",
            "findings": [
                {
                    "statement": "Sourced finding",
                    "source_urls": [
                        "https://www.sqlite.org/wal.html",
                        "https://hallucinated.example.com/fake",
                    ],
                    "is_conflicting": False,
                },
                {
                    "statement": "Unsupported finding",
                    "source_urls": ["https://invented.example.com/nope"],
                    "is_conflicting": False,
                },
            ],
            "conflicts": None,
            "conclusion": "Conclusion",
        }

        with patch.object(
            sarvam_service, "_call_sarvam_json", return_value=mocked_payload
        ):
            result = sarvam_service.synthesize_research("SQLite WAL", sources)

        self.assertEqual(
            result.findings[0].source_urls, ["https://www.sqlite.org/wal.html"]
        )
        self.assertEqual(result.findings[1].source_urls, [])


if __name__ == "__main__":
    unittest.main()
