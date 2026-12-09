import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
import logging
from threading import Barrier
from urllib.parse import parse_qs, urlparse
import uuid
import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from app.api import facebook
from app.core.config import Settings as AppSettings, settings
from app.db import SessionLocal
from app.integrations.meta import (
    DevelopmentPublisher,
    MetaAPIError,
    MetaGraphClient,
    MetaGraphPublisher,
    PublishMedia,
    PublishResult,
    PublishingDisabled,
)
from app.main import app
from app.models import (
    ConnectedAccount,
    Page,
    Post,
    PublishLog,
    ScheduledPost,
    SchedulingSettings,
    Source,
    SourcePermission,
    User,
)
from app.services.scheduling import create_manual_schedule
from app.services.token_vault import TokenVaultError, decrypt_credentials, encrypt_credentials
from app.workers import tasks

client = TestClient(app, base_url="https://testserver")


def register_admin():
    email = f"{uuid.uuid4().hex}@example.com"
    password = "StrongPassword123!"
    response = client.post("/api/auth/register", json={
        "email": email,
        "password": password,
        "full_name": "Phase Three Admin",
        "language": "en",
    })
    assert response.status_code == 201
    db = SessionLocal()
    try:
        user = db.query(User).filter_by(email=email).one()
        user.role = "admin"
        db.commit()
        user_id = user.id
    finally:
        db.close()
    token = client.post("/api/auth/login", json={"email": email, "password": password}).json()["access_token"]
    return user_id, {"Authorization": f"Bearer {token}"}


def test_facebook_destination_and_publishing_history_routes_are_available():
    _, headers = register_admin()
    destination = client.get("/api/facebook/destination", headers=headers)
    assert destination.status_code == 409
    assert destination.json()["error"]["code"] == "facebook_page_not_selected"
    history = client.get("/api/publishing/history?page=1&page_size=100", headers=headers)
    assert history.status_code == 200
    assert history.json()["items"] == []


def seed_page_post(*, status="APPROVED"):
    db = SessionLocal()
    try:
        db.query(Page).update({Page.is_selected: False})
        user = User(
            email=f"{uuid.uuid4().hex}@example.com",
            password_hash="test-hash",
            full_name="Publisher",
            role="admin",
        )
        db.add(user)
        db.flush()
        account = ConnectedAccount(
            user_id=user.id,
            provider="meta",
            encrypted_credentials=encrypt_credentials({
                "user_access_token": "private-user-token",
                "page_tokens": {"page-" + uuid.uuid4().hex: "private-page-token"},
            }),
            granted_permissions=["pages_show_list", "pages_read_engagement", "pages_manage_posts"],
        )
        db.add(account)
        db.flush()
        external_id = next(iter(decrypt_credentials(account.encrypted_credentials)["page_tokens"]))
        credentials = decrypt_credentials(account.encrypted_credentials)
        page = Page(
            external_id=external_id,
            name="Authorized destination",
            is_connected=True,
            owner_user_id=user.id,
            connection_status="CONNECTED",
            token_reference=account.id,
            is_selected=True,
            tasks=["CREATE_CONTENT"],
        )
        credentials["page_tokens"][external_id] = "private-page-token"
        account.encrypted_credentials = encrypt_credentials(credentials)
        source = Source(
            name="Manual source",
            source_url="https://example.com/source",
            source_type="external",
            access_method="manual_import",
            status="CONNECTED",
        )
        db.add_all([page, source])
        db.flush()
        post = Post(
            source_id=source.id,
            external_post_id=uuid.uuid4().hex,
            original_content="Original caption",
            edited_content="Approved caption",
            source_url="https://example.com/post",
            original_publication_date=datetime.now(timezone.utc),
            status=status,
            hashtags=["phase3"],
            edit_version=3,
        )
        schedule_settings = SchedulingSettings(
            user_id=user.id,
            timezone="Asia/Ho_Chi_Minh",
            time_slots=[
                {"time": "08:00", "enabled": True},
                {"time": "10:00", "enabled": True},
                {"time": "12:00", "enabled": True},
                {"time": "15:00", "enabled": True},
                {"time": "18:00", "enabled": True},
                {"time": "19:00", "enabled": True},
                {"time": "20:30", "enabled": True},
            ],
            working_days=[0, 1, 2, 3, 4, 5, 6],
            daily_limit=5,
            auto_schedule_enabled=True,
        )
        db.add_all([post, schedule_settings])
        db.commit()
        return {
            "user_id": user.id,
            "account_id": account.id,
            "page_id": page.id,
            "external_page_id": page.external_id,
            "post_id": post.id,
            "settings_id": schedule_settings.id,
        }
    finally:
        db.close()


def add_due_schedule(ids, *, status="QUEUED"):
    db = SessionLocal()
    try:
        post = db.get(Post, ids["post_id"])
        if post.status != "APPROVED":
            post = Post(
                source_id=post.source_id,
                external_post_id=uuid.uuid4().hex,
                original_content="Original caption",
                edited_content="Approved caption",
                source_url="https://example.com/post",
                original_publication_date=datetime.now(timezone.utc),
                status="APPROVED",
                hashtags=["phase3"],
                edit_version=3,
            )
            db.add(post)
            db.flush()
        post.status = "SCHEDULED"
        scheduled_at = datetime.now(timezone.utc) - timedelta(seconds=2)
        # Multiple worker scenarios may keep an earlier schedule active on the
        # same Page. Move this test schedule back until it occupies a free slot.
        while db.query(ScheduledPost.id).filter(
            ScheduledPost.page_id == ids["page_id"],
            ScheduledPost.scheduled_at == scheduled_at.replace(tzinfo=None),
            ScheduledPost.status.in_(("QUEUED", "PUBLISHING", "PUBLISHED")),
        ).first():
            scheduled_at -= timedelta(seconds=1)
        schedule = ScheduledPost(
            post_id=post.id,
            page_id=ids["page_id"],
            owner_user_id=ids["user_id"],
            scheduled_at=scheduled_at,
            status=status,
            content_version=post.edit_version,
            content_snapshot="Approved caption #phase3",
            media_snapshot=[],
        )
        db.add(schedule)
        db.commit()
        return schedule.id
    finally:
        db.close()


def test_meta_oauth_state_permissions_page_selection_and_token_encryption(monkeypatch):
    user_id, headers = register_admin()
    monkeypatch.setattr(settings, "meta_app_id", "app-id")
    monkeypatch.setattr(settings, "meta_app_secret", "app-secret-only-on-server")
    monkeypatch.setattr(settings, "meta_redirect_uri", "https://content.example/api/facebook/oauth/callback")
    monkeypatch.setattr(settings, "frontend_base_url", "https://content-hunter-fe.vercel.app")
    monkeypatch.setattr(settings, "credential_encryption_key", Fernet.generate_key().decode())
    db = SessionLocal()
    try:
        matched_source = Source(
            name="Page profile URL",
            source_url="https://www.facebook.com/profile.php?id=61574309810465",
            source_type="facebook_page",
            access_method="meta_graph_api",
            status="PENDING_AUTHORIZATION",
        )
        mismatched_source = Source(
            name="Unverified Page URL",
            source_url="https://www.facebook.com/profile.php?id=61574309810466",
            source_type="facebook_page",
            access_method="meta_graph_api",
            status="PENDING_AUTHORIZATION",
        )
        db.add_all([matched_source, mismatched_source])
        db.flush()
        db.add_all([
            SourcePermission(source_id=matched_source.id, permission="pages_show_list", granted=False),
            SourcePermission(source_id=matched_source.id, permission="pages_read_engagement", granted=False),
        ])
        matched_source_id = matched_source.id
        mismatched_source_id = mismatched_source.id
        db.commit()
    finally:
        db.close()


    class FakeMeta:
        async def exchange_code(self, code):
            assert code == "authorization-code"
            return {"access_token": "private-user-token", "expires_in": 3600}

        async def get_user(self, access_token):
            assert access_token == "private-user-token"
            return {"id": "meta-user"}

        async def get_permissions(self, access_token):
            return [{"permission": name, "status": "granted"} for name in (
                "pages_show_list", "pages_read_engagement", "pages_manage_posts",
            )]

        async def get_pages(self, access_token):
            return [{
                "id": "61574309810465",
                "name": "Authorized Page",
                "access_token": "private-page-token",
                "picture": {"data": {"url": "https://example.com/page.png"}},
                "tasks": ["CREATE_CONTENT"],
            }]

        async def get_page_posts(self, page_id, access_token, *, limit=100, after=None):
            assert page_id == "61574309810465"
            assert access_token == "private-page-token"
            assert limit == 1
            return {"data": []}

    monkeypatch.setattr(facebook, "MetaGraphClient", FakeMeta)
    start = client.post("/api/facebook/oauth/start?locale=en", headers=headers)
    assert start.status_code == 200
    authorization_url = start.json()["authorization_url"]
    state = parse_qs(urlparse(authorization_url).query)["state"][0]
    assert "pages_manage_posts" in parse_qs(urlparse(authorization_url).query)["scope"][0]
    invalid = client.get("/api/facebook/oauth/callback?code=authorization-code&state=wrong", follow_redirects=False)
    assert invalid.status_code == 303
    assert invalid.headers["location"] == (
        "https://content-hunter-fe.vercel.app/vi/settings/facebook"
        "?status=error&reason=invalid_oauth_state"
    )
    callback = client.get(
        f"/api/facebook/oauth/callback?code=authorization-code&state={state}",
        follow_redirects=False,
    )
    assert callback.status_code == 303
    assert callback.headers["location"] == (
        "https://content-hunter-fe.vercel.app/en/settings/facebook?status=connected"
    )
    assert "private-user-token" not in callback.headers["location"]
    client.cookies.set(facebook.OAUTH_COOKIE, state, path="/api/facebook/oauth/callback")
    replay = client.get(
        f"/api/facebook/oauth/callback?code=authorization-code&state={state}",
        follow_redirects=False,
    )
    assert replay.status_code == 303
    assert replay.headers["location"] == (
        "https://content-hunter-fe.vercel.app/vi/settings/facebook"
        "?status=error&reason=invalid_oauth_state"
    )

    denied_start = client.post("/api/facebook/oauth/start?locale=en", headers=headers)
    denied_state = parse_qs(urlparse(denied_start.json()["authorization_url"]).query)["state"][0]
    denied_url = (
        "/api/facebook/oauth/callback?error=access_denied&error_description=private&state="
        f"{denied_state}"
    )
    denied = client.get(
        denied_url,
        follow_redirects=False,
    )
    assert denied.status_code == 303
    assert denied.headers["location"] == (
        "https://content-hunter-fe.vercel.app/en/settings/facebook?status=denied"
    )
    assert "private" not in denied.headers["location"]

    state_response = client.get("/api/facebook/status", headers=headers)
    assert state_response.status_code == 200
    payload = state_response.json()
    assert payload["permissions"] == [
        {"name": "pages_show_list", "granted": True},
        {"name": "pages_read_engagement", "granted": True},
        {"name": "pages_manage_posts", "granted": True},
    ]
    page_id = payload["pages"][0]["id"]
    assert "private-page-token" not in state_response.text
    db = SessionLocal()
    try:
        account = db.query(ConnectedAccount).filter_by(user_id=user_id, provider="meta").one()
        assert "private-user-token" not in account.encrypted_credentials
        assert "private-page-token" not in account.encrypted_credentials
        decrypted = decrypt_credentials(account.encrypted_credentials)
        assert decrypted["page_tokens"]["61574309810465"] == "private-page-token"
        matched_source = db.get(Source, matched_source_id)
        assert matched_source.external_id == "61574309810465"
        assert matched_source.status == "CONNECTED"
        assert matched_source.error_message is None
        matched_permissions = {
            row.permission: row.granted
            for row in db.query(SourcePermission).filter_by(source_id=matched_source.id).all()
        }
        assert matched_permissions == {"pages_show_list": True, "pages_read_engagement": True}
        mismatched_source = db.get(Source, mismatched_source_id)
        assert mismatched_source.external_id is None
        assert mismatched_source.status == "PENDING_AUTHORIZATION"
        assert "did not return this Page" in mismatched_source.error_message
    finally:
        db.close()
    db = SessionLocal()
    try:
        account = db.query(ConnectedAccount).filter_by(user_id=user_id, provider="meta").one()
        account.granted_permissions = ["pages_show_list"]
        db.commit()
    finally:
        db.close()
    missing_permission = client.post("/api/facebook/pages/select", headers=headers, json={"page_id": page_id})
    assert missing_permission.status_code == 403
    assert "pages_read_engagement" in missing_permission.json()["error"]["message"]["missing_permissions"]
    db = SessionLocal()
    try:
        account = db.query(ConnectedAccount).filter_by(user_id=user_id, provider="meta").one()
        account.granted_permissions = ["pages_show_list", "pages_read_engagement", "pages_manage_posts"]
        db.commit()
    finally:
        db.close()
    selected = client.post("/api/facebook/pages/select", headers=headers, json={"page_id": page_id})
    assert selected.status_code == 200
    assert selected.json()["connection_status"] == "CONNECTED"
    _, other_headers = register_admin()
    unauthorized = client.post("/api/facebook/pages/select", headers=other_headers, json={"page_id": page_id})
    assert unauthorized.status_code == 404
    db = SessionLocal()
    try:
        account = db.query(ConnectedAccount).filter_by(user_id=user_id, provider="meta").one()
        account.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    finally:
        db.close()
    expired = client.get("/api/facebook/status", headers=headers)
    assert expired.status_code == 200
    assert expired.json()["connected"] is False
    assert expired.json()["selected_page_id"] is None
    assert expired.json()["pages"][0]["connection_status"] == "EXPIRED"
    db = SessionLocal()
    try:
        page = db.get(Page, uuid.UUID(page_id))
        page.is_selected = False
        db.commit()
    finally:
        db.close()


def test_meta_oauth_keeps_profile_source_pending_when_read_permission_is_missing(monkeypatch):
    _, headers = register_admin()
    monkeypatch.setattr(settings, "meta_app_id", "app-id")
    monkeypatch.setattr(settings, "meta_app_secret", "app-secret-only-on-server")
    monkeypatch.setattr(settings, "meta_redirect_uri", "https://content.example/api/facebook/oauth/callback")
    monkeypatch.setattr(settings, "frontend_base_url", "https://content-hunter-fe.vercel.app")
    monkeypatch.setattr(settings, "credential_encryption_key", Fernet.generate_key().decode())
    db = SessionLocal()
    try:
        source = Source(
            name="Read permission missing",
            source_url="https://www.facebook.com/profile.php?id=61574309810465",
            source_type="facebook_page",
            access_method="meta_graph_api",
            status="PENDING_AUTHORIZATION",
        )
        db.add(source)
        db.flush()
        source_id = source.id
        db.commit()
    finally:
        db.close()

    class FakeMeta:
        async def exchange_code(self, code):
            return {"access_token": "private-user-token", "expires_in": 3600}

        async def get_user(self, access_token):
            return {"id": "meta-user"}

        async def get_permissions(self, access_token):
            return [
                {"permission": "pages_show_list", "status": "granted"},
                {"permission": "pages_manage_posts", "status": "granted"},
            ]

        async def get_pages(self, access_token):
            return [{
                "id": "61574309810465",
                "name": "Authorized Page",
                "access_token": "private-page-token",
                "tasks": ["CREATE_CONTENT"],
            }]

    monkeypatch.setattr(facebook, "MetaGraphClient", FakeMeta)
    start = client.post("/api/facebook/oauth/start?locale=vi", headers=headers)
    state = parse_qs(urlparse(start.json()["authorization_url"]).query)["state"][0]
    callback = client.get(
        f"/api/facebook/oauth/callback?code=authorization-code&state={state}",
        follow_redirects=False,
    )
    assert callback.status_code == 303
    assert callback.headers["location"].endswith("?status=missing_permissions")

    db = SessionLocal()
    try:
        source = db.get(Source, source_id)
        assert source.external_id == "61574309810465"
        assert source.status == "PENDING_AUTHORIZATION"
        assert "pages_read_engagement" in source.error_message
        permissions = {
            row.permission: row.granted
            for row in db.query(SourcePermission).filter_by(source_id=source.id).all()
        }
        assert permissions == {"pages_show_list": True, "pages_read_engagement": False}
    finally:
        db.close()


def test_token_vault_encrypts_and_rejects_bad_ciphertext(monkeypatch):
    monkeypatch.setattr(settings, "credential_encryption_key", Fernet.generate_key().decode())
    encrypted = encrypt_credentials({"access_token": "secret"})
    assert "secret" not in encrypted
    assert decrypt_credentials(encrypted) == {"access_token": "secret"}
    with pytest.raises(TokenVaultError):
        decrypt_credentials("not-a-fernet-token")


def test_production_configuration_rejects_placeholder_signing_secret_and_bad_meta_key():
    with pytest.raises(ValueError, match="JWT_SECRET"):
        AppSettings(
            environment="production",
            database_url="postgresql://db.example.com/content_hunter",
            jwt_secret="change-this-in-production",
            redis_url="redis://redis.example.com:6379/0",
            _env_file=None,
        )
    with pytest.raises(ValueError, match="DATABASE_URL"):
        AppSettings(
            environment="production",
            jwt_secret="unique-production-signing-secret-that-is-long-enough",
            database_url="sqlite:///./content_hunter.db",
            redis_url="redis://redis.example.com:6379/0",
            _env_file=None,
        )
    with pytest.raises(ValueError, match="Fernet"):
        AppSettings(
            environment="production",
            jwt_secret="unique-production-signing-secret-that-is-long-enough",
            database_url="postgresql://db.example.com/content_hunter",
            redis_url="redis://redis.example.com:6379/0",
            meta_app_id="app-id",
            meta_app_secret="app-secret",
            meta_redirect_uri="https://example.com/api/facebook/oauth/callback",
            credential_encryption_key="not-a-fernet-key",
            _env_file=None,
        )


def test_manual_scheduler_enforces_approval_timezone_slot_and_daily_limit():
    settings.credential_encryption_key = Fernet.generate_key().decode()
    ids = seed_page_post()
    db = SessionLocal()
    try:
        page = db.get(Page, ids["page_id"])
        settings_row = db.get(SchedulingSettings, ids["settings_id"])
        settings_row.daily_limit = 1
        source = db.get(Source, db.get(Post, ids["post_id"]).source_id)
        zone = timezone(timedelta(hours=7))
        tomorrow = (datetime.now(zone) + timedelta(days=1)).date()
        first_time = datetime.combine(tomorrow, time(8, 0), tzinfo=zone)
        first_post = db.get(Post, ids["post_id"])
        scheduled = create_manual_schedule(
            db,
            post=first_post,
            page=page,
            row=settings_row,
            scheduled_at=first_time,
            owner_user_id=ids["user_id"],
        )
        db.commit()
        assert scheduled.scheduled_at.replace(tzinfo=timezone.utc) == first_time.astimezone(timezone.utc)
        assert scheduled.content_version == first_post.edit_version
        assert scheduled.content_snapshot.endswith("#phase3")
        with pytest.raises(ValueError, match="Only active approved"):
            create_manual_schedule(
                db,
                post=first_post,
                page=page,
                row=settings_row,
                scheduled_at=first_time + timedelta(hours=2),
                owner_user_id=ids["user_id"],
                override_rules=True,
            )

        second_post = Post(
            source_id=source.id,
            external_post_id=uuid.uuid4().hex,
            original_content="Second caption",
            source_url="https://example.com/second",
            original_publication_date=datetime.now(timezone.utc),
            status="APPROVED",
        )
        db.add(second_post)
        db.flush()
        later_time = datetime.combine(tomorrow, time(10, 0), tzinfo=zone)
        with pytest.raises(ValueError, match="daily publishing limit"):
            create_manual_schedule(
                db,
                post=second_post,
                page=page,
                row=settings_row,
                scheduled_at=later_time,
                owner_user_id=ids["user_id"],
            )
        second_post.status = "REJECTED"
        with pytest.raises(ValueError, match="Only active approved"):
            create_manual_schedule(
                db,
                post=second_post,
                page=page,
                row=settings_row,
                scheduled_at=later_time,
                owner_user_id=ids["user_id"],
                override_rules=True,
            )
    finally:
        db.rollback()
        db.close()


def test_scheduler_row_lock_prevents_two_posts_from_booking_the_same_slot():
    ids = seed_page_post()
    db = SessionLocal()
    try:
        original = db.get(Post, ids["post_id"])
        second = Post(
            source_id=original.source_id,
            external_post_id=uuid.uuid4().hex,
            original_content="Second approved caption",
            source_url="https://example.com/second-concurrent",
            original_publication_date=datetime.now(timezone.utc),
            status="APPROVED",
        )
        db.add(second)
        db.commit()
        second_id = second.id
    finally:
        db.close()

    zone = timezone(timedelta(hours=7))
    target = datetime.combine((datetime.now(zone) + timedelta(days=1)).date(), time(8, 0), tzinfo=zone)
    barrier = Barrier(2)

    def schedule(post_id):
        db = SessionLocal()
        try:
            page = db.get(Page, ids["page_id"])
            row = db.get(SchedulingSettings, ids["settings_id"])
            post = db.get(Post, post_id)
            barrier.wait()
            try:
                create_manual_schedule(
                    db,
                    post=post,
                    page=page,
                    row=row,
                    scheduled_at=target,
                    owner_user_id=ids["user_id"],
                )
                db.commit()
                return True
            except ValueError:
                db.rollback()
                return False
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(schedule, [ids["post_id"], second_id]))
    assert outcomes.count(True) == 1
    assert outcomes.count(False) == 1
    db = SessionLocal()
    try:
        assert db.query(ScheduledPost).filter_by(
            page_id=ids["page_id"],
            scheduled_at=target.astimezone(timezone.utc),
            status="QUEUED",
        ).count() == 1
    finally:
        db.close()


def test_rejected_post_cannot_enter_the_publishing_scheduler():
    ids = seed_page_post(status="REJECTED")
    _, headers = register_admin()
    response = client.post(
        "/api/schedule/now",
        headers=headers,
        json={"post_id": str(ids["post_id"])},
    )
    assert response.status_code == 409


def test_worker_claim_is_atomic_and_successful_mock_publishes_once(monkeypatch):
    monkeypatch.setattr(settings, "credential_encryption_key", Fernet.generate_key().decode())
    ids = seed_page_post()
    schedule_id = add_due_schedule(ids)
    barrier = Barrier(2)

    def claim():
        db = SessionLocal()
        try:
            barrier.wait()
            return tasks._claim_schedule(db, schedule_id) is not None
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        claim_results = list(executor.map(lambda _: claim(), range(2)))
    assert claim_results.count(True) == 1
    db = SessionLocal()
    try:
        assert tasks._claim_schedule(db, schedule_id) is None
        assert db.query(PublishLog).filter_by(scheduled_post_id=schedule_id).count() == 1
    finally:
        db.close()

    class MockPublisher:
        async def publish(self, page_id, access_token, message, media):
            assert page_id == ids["external_page_id"]
            assert access_token == "private-page-token"
            assert message == "Approved caption #phase3"
            assert media == []
            return PublishResult("meta-page_post-1", {"id": "meta-page_post-1"})

    monkeypatch.setattr(tasks, "create_publisher", lambda: MockPublisher())
    success_schedule_id = add_due_schedule(ids)
    assert tasks._process_schedule(success_schedule_id) is True
    db = SessionLocal()
    try:
        schedule = db.get(ScheduledPost, success_schedule_id)
        assert schedule.status == "PUBLISHED"
        assert db.query(PublishLog).filter_by(scheduled_post_id=success_schedule_id).count() == 1
    finally:
        db.close()


def test_mocked_meta_publish_and_ambiguous_result_never_retry_automatically(monkeypatch):
    monkeypatch.setattr(settings, "credential_encryption_key", Fernet.generate_key().decode())
    ids = seed_page_post()
    schedule_id = add_due_schedule(ids)

    class AmbiguousPublisher:
        async def publish(self, page_id, access_token, message, media):
            raise MetaAPIError("Network outcome unknown", code="META_TIMEOUT", ambiguous=True)

    monkeypatch.setattr(tasks, "create_publisher", lambda: AmbiguousPublisher())
    assert tasks._process_schedule(schedule_id) is False
    assert tasks._process_schedule(schedule_id) is False
    db = SessionLocal()
    try:
        schedule = db.get(ScheduledPost, schedule_id)
        assert schedule.status == "UNKNOWN"
        assert db.query(PublishLog).filter_by(scheduled_post_id=schedule_id).count() == 1
        assert db.query(PublishLog).filter_by(scheduled_post_id=schedule_id).one().status == "UNKNOWN"
    finally:
        db.close()

    _, headers = register_admin()
    retry = client.post(f"/api/schedule/{schedule_id}/retry", headers=headers)
    assert retry.status_code == 409


def test_worker_rejects_page_missing_feed_publishing_permission(monkeypatch):
    ids = seed_page_post()
    schedule_id = add_due_schedule(ids)
    db = SessionLocal()
    try:
        account = db.query(ConnectedAccount).filter_by(user_id=ids["user_id"], provider="meta").one()
        account.granted_permissions = ["pages_show_list", "pages_manage_posts"]
        db.commit()
    finally:
        db.close()

    def publisher_must_not_run():
        raise AssertionError("A Meta publish request must not run without pages_read_engagement")

    monkeypatch.setattr(tasks, "create_publisher", publisher_must_not_run)
    assert tasks._process_schedule(schedule_id) is False
    db = SessionLocal()
    try:
        schedule = db.get(ScheduledPost, schedule_id)
        attempt = db.query(PublishLog).filter_by(scheduled_post_id=schedule_id).one()
        assert schedule.status == "FAILED"
        assert attempt.error_code == "FACEBOOK_PERMISSION_MISSING"
    finally:
        db.close()


def test_definite_meta_failure_is_recorded_and_safe_retry_is_accepted(monkeypatch):
    monkeypatch.setattr(settings, "credential_encryption_key", Fernet.generate_key().decode())
    ids = seed_page_post()
    schedule_id = add_due_schedule(ids)

    class DefiniteFailurePublisher:
        async def publish(self, page_id, access_token, message, media):
            raise MetaAPIError("Meta rejected the content.", code="400", ambiguous=False)

    monkeypatch.setattr(tasks, "create_publisher", lambda: DefiniteFailurePublisher())
    assert tasks._process_schedule(schedule_id) is False
    db = SessionLocal()
    try:
        schedule = db.get(ScheduledPost, schedule_id)
        assert schedule.status == "FAILED"
        attempt = db.query(PublishLog).filter_by(scheduled_post_id=schedule_id).one()
        assert attempt.status == "FAILED"
        assert attempt.error_code == "400"
    finally:
        db.close()
    _, headers = register_admin()
    retry = client.post(f"/api/schedule/{schedule_id}/retry", headers=headers)
    assert retry.status_code == 202
    assert retry.json()["status"] == "QUEUED"


def test_development_adapter_never_claims_to_publish():
    with pytest.raises(PublishingDisabled):
        asyncio.run(DevelopmentPublisher().publish("page", "token", "caption", []))


def test_meta_graph_publisher_uses_official_feed_edge_and_redacts_tokens_from_http_logs(caplog):
    requests = []

    async def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"id": "page-id_post-id"})

    client_transport = httpx.MockTransport(handler)
    publisher = MetaGraphPublisher(MetaGraphClient(api_version="v27.0", transport=client_transport))
    with caplog.at_level(logging.INFO, logger="httpx"):
        result = asyncio.run(publisher.publish("page-id", "secret-page-token", "Caption", []))
        asyncio.run(MetaGraphClient(
            api_version="v27.0",
            transport=client_transport,
        ).get_user("secret-user-token"))
    assert result.facebook_post_id == "page-id_post-id"
    assert requests[0].url.path == "/v27.0/page-id/feed"
    assert "secret-page-token" not in str(requests[0].url)
    assert b"secret-page-token" in requests[0].content
    assert "secret-page-token" not in caplog.text
    assert "secret-user-token" not in caplog.text
    assert "redacted" in caplog.text


def test_meta_publisher_rejects_webp_before_network_request():
    requests = []

    async def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"id": "unexpected"})

    publisher = MetaGraphPublisher(MetaGraphClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(ValueError, match="JPEG and PNG"):
        asyncio.run(publisher.publish(
            "page-id",
            "page-token",
            "Caption",
            [PublishMedia("image.webp", "image/webp", b"fake-image")],
        ))
    assert requests == []


def test_meta_error_payload_and_message_do_not_expose_tokens(monkeypatch):
    secret = "private-user-token"
    monkeypatch.setattr(settings, "meta_app_secret", "private-app-secret")

    async def handler(request):
        return httpx.Response(400, json={
            "error": {
                "code": 190,
                "message": f"Invalid token {secret} and app secret private-app-secret",
                "fb_exchange_token": secret,
            },
        })

    graph = MetaGraphClient(transport=httpx.MockTransport(handler))
    with pytest.raises(MetaAPIError) as error:
        asyncio.run(graph.request_json("GET", "/me", access_token=secret))
    assert secret not in str(error.value)
    assert "private-app-secret" not in str(error.value)
    assert error.value.payload["error"]["fb_exchange_token"] == "[redacted]"
