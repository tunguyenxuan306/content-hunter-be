from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import uuid
from fastapi.testclient import TestClient
from pydantic import ValidationError
from app.main import app
from app.core.config import Settings, settings as app_settings
from app.db import engine
from sqlalchemy import text

client = TestClient(app, base_url="https://testserver")


def test_health():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["database"] == "ready"
    assert response.json()["database_type"] == "postgresql"
    assert response.json()["database_connected"] is True


def test_test_database_is_migrated_to_the_preserved_phase_three_head():
    with engine.connect() as connection:
        revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    assert revision == "20261210_brand_ownership"


def test_health_reports_database_unavailable_without_leaking_connection_details(monkeypatch):
    def fail_connect():
        raise RuntimeError("private connection detail")

    monkeypatch.setattr(engine, "connect", fail_connect)
    response = client.get("/api/health")
    assert response.status_code == 503
    assert response.json()["database"] == "unavailable_or_uninitialized"
    assert "private connection detail" not in response.text


def test_production_health_requires_redis(monkeypatch):
    class FakeRedis:
        def __init__(self, available):
            self.available = available

        def ping(self):
            return self.available

        def close(self):
            pass

    monkeypatch.setattr(app_settings, "environment", "production")
    monkeypatch.setattr("app.main.Redis.from_url", lambda *args, **kwargs: FakeRedis(False))
    unavailable = client.get("/api/health")
    assert unavailable.status_code == 503
    assert unavailable.json()["database"] == "ready"
    assert unavailable.json()["database_connected"] is True
    assert unavailable.json()["redis_connected"] is False

    monkeypatch.setattr("app.main.Redis.from_url", lambda *args, **kwargs: FakeRedis(True))
    available = client.get("/api/health")
    assert available.status_code == 200
    assert available.json()["redis_connected"] is True


def test_concurrent_first_registration_grants_exactly_one_admin():
    from app.db import SessionLocal
    from app.models import User

    db = SessionLocal()
    try:
        users_before = db.query(User.id).count()
    finally:
        db.close()

    barrier = Barrier(2)
    emails = [f"bootstrap-{uuid.uuid4().hex}@example.com" for _ in range(2)]

    def register(email):
        barrier.wait()
        with TestClient(app, base_url="https://testserver") as concurrent_client:
            return concurrent_client.post("/api/auth/register", json={
                "email": email,
                "password": "SecurePass123!",
                "full_name": "Bootstrap Account",
                "language": "en",
            })

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(register, emails))
    assert [response.status_code for response in responses] == [201, 201]

    db = SessionLocal()
    try:
        roles = [db.query(User).filter_by(email=email).one().role for email in emails]
    finally:
        db.close()
    expected_admins = 1 if users_before == 0 else 0
    assert roles.count("admin") == expected_admins
    assert roles.count("editor") == 2 - expected_admins


def test_postgres_urls_use_installed_psycopg_v3_driver():
    for value in (
        "postgres://user:password@localhost/content_hunter",
        "postgresql://user:password@localhost/content_hunter",
        "postgresql+psycopg2://user:password@localhost/content_hunter",
    ):
        settings = Settings(database_url=value, _env_file=None)
        assert settings.database_url.startswith("postgresql+psycopg://")


def test_sqlite_and_other_database_urls_are_rejected():
    for value in ("sqlite:///./content_hunter.db", "mysql://user:password@localhost/content_hunter"):
        try:
            Settings(database_url=value, _env_file=None)
        except ValidationError as exc:
            assert value not in str(exc)
        else:
            raise AssertionError("Non-PostgreSQL DATABASE_URL was accepted")


def test_database_url_is_required_without_environment_file(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    try:
        Settings(_env_file=None)
    except ValidationError as exc:
        assert "database_url" in str(exc)
    else:
        raise AssertionError("Missing DATABASE_URL was accepted")


def test_render_marker_requires_production_environment():
    try:
        Settings(
            database_url="postgresql://user:password@localhost/content_hunter_test",
            environment="development",
            RENDER=True,
            _env_file=None,
        )
    except ValueError as exc:
        assert "ENVIRONMENT=production" in str(exc)
    else:
        raise AssertionError("A Render deployment with development environment was accepted")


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
