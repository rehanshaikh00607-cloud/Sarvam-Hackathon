import os
from fastapi.testclient import TestClient

from backend.app.services import auth_service

# Prevent _load_root_dotenv() from loading production Neon DATABASE_URL during SQLite tests.
os.environ.setdefault("DATABASE_URL", "")

TEST_OWNER_PASSWORD = "doit-test-owner-password-123"
TEST_SESSION_SECRET = "doit-test-session-secret-0123456789abcdef0123456789abcdef"
TEST_PASSWORD_HASH = auth_service.hash_password(TEST_OWNER_PASSWORD, iterations=100_000)


def configure_test_auth_env() -> None:
    os.environ["DOIT_OWNER_PASSWORD_HASH"] = TEST_PASSWORD_HASH
    os.environ["DOIT_SESSION_SECRET"] = TEST_SESSION_SECRET


def authenticate_client(client: TestClient) -> TestClient:
    configure_test_auth_env()
    response = client.post("/api/auth/login", json={"password": TEST_OWNER_PASSWORD})
    assert response.status_code == 200, f"Test login failed: {response.status_code} {response.text}"
    return client
