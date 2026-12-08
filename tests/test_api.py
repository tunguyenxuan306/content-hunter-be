from fastapi.testclient import TestClient
from app.main import app
from app.core.config import Settings
from app.db import engine

client = TestClient(app)


def test_health():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["database"] == "ready"
    assert response.json()["database_type"] == "sqlite"


def test_health_reports_database_unavailable_without_leaking_connection_details(monkeypatch):
    def fail_connect():
        raise RuntimeError("private connection detail")

    monkeypatch.setattr(engine, "connect", fail_connect)
    response = client.get("/api/health")
    assert response.status_code == 503
    assert response.json()["database"] == "unavailable_or_uninitialized"
    assert "private connection detail" not in response.text


def test_postgres_urls_use_installed_psycopg_v3_driver():
    for value in (
        "postgres://user:password@localhost/content_hunter",
        "postgresql://user:password@localhost/content_hunter",
        "postgresql+psycopg2://user:password@localhost/content_hunter",
    ):
        settings = Settings(database_url=value, _env_file=None)
        assert settings.database_url.startswith("postgresql+psycopg://")


def test_register_and_login():
    email = "admin@example.com"
    registered = client.post("/api/auth/register", json={
        "email": email,
        "password": "SecurePass123!",
        "full_name": "Admin",
        "language": "vi",
        "timezone": "Asia/Ho_Chi_Minh",
    })
    assert registered.status_code in (201, 400)
    login = client.post("/api/auth/login", json={"email": email, "password": "SecurePass123!"})
    assert login.status_code == 200
    assert login.json()["access_token"]
