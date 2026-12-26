import unittest

from fastapi.testclient import TestClient

from backend.app.main import _FRONTEND_DIST_DIR, app
from backend.tests.auth_test_helper import authenticate_client


class ProductionRoutingSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    def test_sensitive_paths_and_hidden_files_are_denied(self) -> None:
        blocked_paths = [
            "/.env",
            "/.env.local",
            "/.git/config",
            "/doit_ai.db",
            "/backend/doit_ai.db",
            "/backend/app/main.py",
            "/../backend/doit_ai.db",
            "/%2e%2e/backend/doit_ai.db",
            "/%252e%252e/backend/doit_ai.db",
            "/%2eenv",
            "/doit_ai.%64%62",
            "/doit_ai.%2564%2562",
            "/archive.sqlite",
            "/archive.sqlite3",
            "/doit_ai.db-wal",
            "/config.bak",
            "/main.py~",
            "/secret.key",
            "/..\\backend\\doit_ai.db",
        ]
        for path in blocked_paths:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertIn(response.status_code, (403, 404), f"Expected 403/404 for {path}, got {response.status_code}")
                body = response.text
                self.assertNotIn("SARVAM_API_KEY", body)
                self.assertNotIn("SQLite format 3", body)
                self.assertNotIn("def serve_spa_frontend", body)
                self.assertNotIn("<!doctype html>", body.lower())

    def test_unknown_api_routes_return_json_404(self) -> None:
        for path in ("/api/nonexistent", "/api/unknown/nested", "/api"):
            with self.subTest(path=path, auth=False):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 401)
                self.assertIn("application/json", response.headers.get("content-type", ""))

        authed_client = authenticate_client(TestClient(app))
        for path in ("/api/nonexistent", "/api/unknown/nested", "/api"):
            with self.subTest(path=path, auth=True):
                response = authed_client.get(path)
                self.assertEqual(response.status_code, 404)
                self.assertIn("application/json", response.headers.get("content-type", ""))
                self.assertEqual(response.json(), {"detail": "Not found."})

    def test_valid_spa_routes_return_html_shell(self) -> None:
        if not (_FRONTEND_DIST_DIR / "index.html").is_file():
            self.skipTest("frontend/dist/index.html not built")
        for path in ("/", "/missions", "/settings", "/tasks", "/my-day", "/documents"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertIn("text/html", response.headers.get("content-type", ""))
                self.assertIn("<!doctype html>", response.text.lower())


if __name__ == "__main__":
    unittest.main()
