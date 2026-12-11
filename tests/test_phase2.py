import io
import uuid
from datetime import datetime, timedelta, timezone
from PIL import Image
from fastapi.testclient import TestClient
import pytest
from app.main import app
from app.core.config import settings
from app.db import SessionLocal
from app.models import ConnectedAccount, Page, User
from app.services.storage import PersistentStorageUnavailable, _client

client = TestClient(app, base_url="https://testserver")


def account():
    email = f"{uuid.uuid4().hex}@example.com"
    password = "StrongPassword123!"
    response = client.post("/api/auth/register", json={
        "email": email,
        "password": password,
        "full_name": "Test User",
        "language": "vi",
    })
    assert response.status_code == 201
    session = SessionLocal()
    try:
        user = session.query(User).filter_by(email=email).one()
        user.role = "admin"
        session.commit()
    finally:
        session.close()
    login = client.post("/api/auth/login", json={"email": email, "password": password})
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def source(headers, source_type="external", access_method="manual_import"):
    response = client.post("/api/sources", headers=headers, json={
        "name": "Authorized source",
        "source_url": "https://example.com/source",
        "external_id": "source-" + uuid.uuid4().hex,
        "source_type": source_type,
        "access_method": access_method,
        "collection_frequency_minutes": 60,
        "keywords": ["news"],
    })
    assert response.status_code == 201
    return response.json()


def test_source_crud_and_unsupported_group_status():
    headers = account()
    created = source(headers, source_type="facebook_group", access_method="scraping")
    assert created["status"] == "UNSUPPORTED"
    updated = client.patch(f"/api/sources/{created['id']}", headers=headers, json={"enabled": False})
    assert updated.status_code == 200
    assert updated.json()["enabled"] is False
    assert client.post(f"/api/sources/{created['id']}/scan", headers=headers).status_code == 409
    assert client.patch(f"/api/sources/{created['id']}", headers=headers, json={"enabled": True}).status_code == 200
    detail = client.get(f"/api/sources/{created['id']}", headers=headers)
    assert detail.status_code == 200
    scan = client.post(f"/api/sources/{created['id']}/scan", headers=headers)
    assert scan.status_code == 202
    assert scan.json()["status"] == "BLOCKED"
    deleted = client.delete(f"/api/sources/{created['id']}", headers=headers)
    assert deleted.status_code == 204
    assert client.get(f"/api/sources/{created['id']}", headers=headers).status_code == 200


def test_repeated_manual_scan_requests_reuse_active_job(monkeypatch):
    headers = account()
    created = source(headers, source_type="external", access_method="meta_graph_api")
    monkeypatch.setattr(settings, "meta_public_page_access_enabled", True)
    monkeypatch.setattr(settings, "meta_public_content_system_user_token", "test-only-token")
    queued = []
    monkeypatch.setattr("app.api.sources.scan_source_job.delay", lambda job_id: queued.append(job_id))

    first = client.post(f"/api/sources/{created['id']}/scan", headers=headers)
    second = client.post(f"/api/sources/{created['id']}/scan", headers=headers)

    assert first.status_code == second.status_code == 202
    assert first.json()["id"] == second.json()["id"]
    assert queued == [first.json()["id"]]


def test_editor_can_manage_only_their_own_manual_sources():
    email = f"{uuid.uuid4().hex}@example.com"
    password = "StrongPassword123!"
    assert client.post("/api/auth/register", json={
        "email": email,
        "password": password,
        "full_name": "Editor",
        "language": "en",
    }).status_code == 201
    token = client.post("/api/auth/login", json={"email": email, "password": password}).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    response = client.post("/api/sources", headers=headers, json={
        "name": "No admin access",
        "source_url": "https://example.com",
        "source_type": "external",
        "access_method": "manual_import",
    })
    assert response.status_code == 201
    source_id = response.json()["id"]
    assert client.get(f"/api/sources/{source_id}", headers=headers).status_code == 200

    other_email = f"{uuid.uuid4().hex}@example.com"
    assert client.post("/api/auth/register", json={
        "email": other_email,
        "password": password,
        "full_name": "Another Editor",
        "language": "en",
    }).status_code == 201
    other_token = client.post("/api/auth/login", json={
        "email": other_email,
        "password": password,
    }).json()["access_token"]
    other_headers = {"Authorization": f"Bearer {other_token}"}
    assert source_id not in {item["id"] for item in client.get("/api/sources", headers=other_headers).json()}
    assert client.get(f"/api/sources/{source_id}", headers=other_headers).status_code == 404
    assert client.patch(f"/api/sources/{source_id}", headers=other_headers, json={"name": "Hijack"}).status_code == 404


def test_editor_content_approvals_and_dashboard_are_owner_scoped():
    accounts = []
    for name in ("Content Owner", "Other Editor"):
        email = f"{uuid.uuid4().hex}@example.com"
        password = "StrongPassword123!"
        assert client.post("/api/auth/register", json={
            "email": email,
            "password": password,
            "full_name": name,
            "language": "en",
        }).status_code == 201
        db = SessionLocal()
        try:
            account_row = db.query(User).filter_by(email=email).one()
            account_row.role = "editor"
            db.commit()
        finally:
            db.close()
        token = client.post("/api/auth/login", json={"email": email, "password": password}).json()["access_token"]
        accounts.append({"Authorization": f"Bearer {token}"})

    owner_headers, other_headers = accounts
    owner_source = source(owner_headers)
    post_response = client.post("/api/posts", headers=owner_headers, json={
        "source_id": owner_source["id"],
        "external_post_id": f"manual-{uuid.uuid4().hex}",
        "original_content": "Reference text supplied by the owner.",
        "source_url": "https://example.com/reference",
        "original_publication_date": datetime.now(timezone.utc).isoformat(),
    })
    assert post_response.status_code == 201
    post_id = post_response.json()["id"]

    assert client.get("/api/posts", headers=other_headers).json()["total"] == 0
    assert client.get(f"/api/posts/{post_id}", headers=other_headers).status_code == 404
    assert client.post(f"/api/posts/{post_id}/submit-review", headers=other_headers).status_code == 404
    assert client.post("/api/schedule/now", headers=other_headers, json={"post_id": post_id}).status_code == 404

    assert client.post(f"/api/posts/{post_id}/submit-review", headers=owner_headers).status_code == 200
    assert client.get("/api/approvals", headers=other_headers).json() == []
    assert client.get(f"/api/approvals/{post_id}/history", headers=other_headers).status_code == 404
    summary = client.get("/api/dashboard/summary", headers=other_headers).json()
    assert summary["active_sources"] == 0
    assert summary["pending_review"] == 0


def test_editor_cannot_discover_an_administrators_selected_destination_page():
    admin_headers = account()
    email = f"{uuid.uuid4().hex}@example.com"
    password = "StrongPassword123!"
    registration = client.post("/api/auth/register", json={
        "email": email, "password": password, "full_name": "Editor", "language": "en",
    })
    assert registration.status_code == 201
    token = client.post("/api/auth/login", json={"email": email, "password": password}).json()["access_token"]
    editor_headers = {"Authorization": f"Bearer {token}"}
    db = SessionLocal()
    try:
        db.query(Page).update({Page.is_selected: False})
        admin_email = client.get("/api/auth/me", headers=admin_headers).json()["email"]
        admin = db.query(User).filter_by(email=admin_email).one()
        account_row = ConnectedAccount(
            user_id=admin.id,
            provider="meta",
            encrypted_credentials="unused-by-destination-lookup",
            granted_permissions=[],
        )
        db.add(account_row)
        db.flush()
        db.add(Page(
            external_id=f"page-{uuid.uuid4().hex}",
            name="Admin private destination",
            owner_user_id=admin.id,
            token_reference=account_row.id,
            is_connected=True,
            connection_status="CONNECTED",
            is_selected=True,
        ))
        db.commit()
    finally:
        db.close()
    assert client.get("/api/facebook/destination", headers=admin_headers).status_code == 200
    assert client.get("/api/facebook/destination", headers=editor_headers).status_code == 404


def test_brand_profile_is_saved_per_user_and_not_shared():
    headers = []
    for name in ("Brand Owner", "Second Editor"):
        email = f"{uuid.uuid4().hex}@example.com"
        password = "StrongPassword123!"
        assert client.post("/api/auth/register", json={
            "email": email,
            "password": password,
            "full_name": name,
            "language": "vi",
        }).status_code == 201
        db = SessionLocal()
        try:
            user = db.query(User).filter_by(email=email).one()
            user.role = "editor"
            db.commit()
        finally:
            db.close()
        token = client.post("/api/auth/login", json={"email": email, "password": password}).json()["access_token"]
        headers.append({"Authorization": f"Bearer {token}"})

    owner_headers, other_headers = headers
    profile = {
        "brand_name": "Verified Brand",
        "business_description": "Provides language classes.",
        "industry": "Education",
        "products_services": ["English classes"],
        "target_audience": "Adult learners",
        "voice_tone": "Clear and supportive",
        "content_style": "Short educational posts",
        "preferred_keywords": ["practice"],
        "prohibited_keywords": ["guaranteed fluency"],
        "key_messages": ["Learn at your pace"],
        "default_cta": "Learn more",
        "contact_info": {"phone": "Only if verified"},
        "content_rules": "Never invent prices or guarantees.",
        "verified_facts": ["Online classes are available."],
        "language": "en",
    }
    saved = client.put("/api/brands/me", headers=owner_headers, json=profile)
    assert saved.status_code == 200
    assert saved.json()["brand_name"] == "Verified Brand"
    own_read = client.get("/api/brands/me", headers=owner_headers)
    assert own_read.status_code == 200
    assert own_read.json()["profile"]["verified_facts"] == ["Online classes are available."]
    other_read = client.get("/api/brands/me", headers=other_headers)
    assert other_read.status_code == 200
    assert other_read.json()["profile"] is None


def test_content_duplicate_edit_preservation_filters_and_approval():
    headers = account()
    origin = source(headers)
    payload = {
        "source_id": origin["id"],
        "external_post_id": "post-" + uuid.uuid4().hex,
        "original_content": "Original Vietnamese content",
        "source_url": "https://example.com/post",
        "original_publication_date": datetime.now(timezone.utc).isoformat(),
    }
    created = client.post("/api/posts", headers=headers, json=payload)
    assert created.status_code == 201
    post = created.json()
    duplicate = client.post("/api/posts", headers=headers, json=payload)
    assert duplicate.status_code == 409

    updated = client.patch(f"/api/posts/{post['id']}", headers=headers, json={
        "edited_content": "Edited text",
        "hashtags": ["tag"],
        "expected_version": 0,
    })
    assert updated.status_code == 200
    assert updated.json()["original_content"] == payload["original_content"]
    assert updated.json()["edited_content"] == "Edited text"
    stale = client.patch(f"/api/posts/{post['id']}", headers=headers, json={
        "edited_content": "Lost update",
        "hashtags": [],
        "expected_version": 0,
    })
    assert stale.status_code == 409
    assert client.post(f"/api/posts/{post['id']}/submit-review", headers=headers).status_code == 200
    approved = client.post(f"/api/approvals/{post['id']}/approve", headers=headers, json={"note": "Reviewed"})
    assert approved.status_code == 200
    assert approved.json()["status"] == "APPROVED"
    history = client.get(f"/api/approvals/{post['id']}/history", headers=headers)
    assert history.status_code == 200
    assert history.json()[0]["user_name"] == "Test User"
    listing = client.get("/api/posts?search=Edited&page=1&page_size=5", headers=headers)
    assert listing.status_code == 200
    assert any(item["id"] == post["id"] for item in listing.json()["items"])


def test_media_upload_preview_metadata_duplicate_and_permission():
    headers = account()
    buffer = io.BytesIO()
    Image.new("RGB", (24, 16), color="blue").save(buffer, format="PNG")
    image = buffer.getvalue()
    fields = {"usage_permissions": "User-created image", "confirm_rights": "true"}
    uploaded = client.post("/api/media/upload", headers=headers, data=fields, files={"file": ("sample.png", image, "image/png")})
    assert uploaded.status_code == 201, uploaded.text
    asset = uploaded.json()
    assert asset["width"] == 24
    assert asset["height"] == 16
    assert asset["permission_status"] == "PERMITTED"
    assert client.get(asset["thumbnail_url"], headers=headers).status_code == 200
    renamed = client.patch(f"/api/media/{asset['id']}", headers=headers, json={"file_name": "../renamed.png"})
    assert renamed.status_code == 200
    assert renamed.json()["file_name"] == "renamed.png"
    other_buffer = io.BytesIO()
    Image.new("RGB", (24, 16), color="red").save(other_buffer, format="PNG")
    other = client.post(
        "/api/media/upload", headers=headers, data=fields,
        files={"file": ("another.png", other_buffer.getvalue(), "image/png")},
    )
    assert other.status_code == 201
    duplicate = client.post("/api/media/upload", headers=headers, data=fields, files={"file": ("again.png", image, "image/png")})
    assert duplicate.status_code == 409
    listing = client.get("/api/media?media_type=image&sort=name", headers=headers)
    assert listing.status_code == 200
    assert listing.json()["total"] == 2
    assert [item["file_name"] for item in listing.json()["items"]] == ["another.png", "renamed.png"]
    videos = client.get("/api/media?media_type=video", headers=headers)
    assert videos.status_code == 200
    assert videos.json()["total"] == 0
    matching = client.get("/api/media?search=renamed", headers=headers)
    assert matching.json()["total"] == 1
    assert listing.json()["storage_usage_bytes"] >= len(image)
    removed = client.delete(f"/api/media/{asset['id']}", headers=headers)
    assert removed.status_code == 204
    assert client.delete(f"/api/media/{other.json()['id']}", headers=headers).status_code == 204


def test_production_media_storage_does_not_fall_back_to_ephemeral_disk(monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "s3_bucket", "")
    with pytest.raises(PersistentStorageUnavailable):
        _client()


def test_post_media_order_updates_relationship_and_version():
    headers = account()
    origin = source(headers)
    post = client.post("/api/posts", headers=headers, json={
        "source_id": origin["id"],
        "external_post_id": "media-order-" + uuid.uuid4().hex,
        "original_content": "Post with media",
        "source_url": "https://example.com/post",
        "original_publication_date": datetime.now(timezone.utc).isoformat(),
    }).json()
    fields = {"usage_permissions": "User-created image", "confirm_rights": "true", "post_id": post["id"]}
    assets = []
    for color in ("red", "green"):
        buffer = io.BytesIO()
        Image.new("RGB", (12, 12), color=color).save(buffer, format="PNG")
        uploaded = client.post(
            "/api/media/upload", headers=headers, data=fields,
            files={"file": (f"{color}.png", buffer.getvalue(), "image/png")},
        )
        assert uploaded.status_code == 201, uploaded.text
        assets.append(uploaded.json())

    reordered = client.put(f"/api/media/posts/{post['id']}/order", headers=headers, json={
        "media_asset_ids": [assets[1]["id"], assets[0]["id"]],
        "expected_version": 0,
    })
    assert reordered.status_code == 200, reordered.text
    assert reordered.json()["media_asset_ids"] == [assets[1]["id"], assets[0]["id"]]
    refreshed = client.get(f"/api/posts/{post['id']}", headers=headers)
    assert refreshed.status_code == 200
    assert refreshed.json()["media_asset_ids"] == [assets[1]["id"], assets[0]["id"]]
    assert refreshed.json()["edit_version"] == 1


def test_approval_is_required_and_api_requires_authentication():
    assert client.get("/api/sources").status_code == 401
    assert client.post("/api/schedule", json={}).status_code == 401
    headers = account()
    origin = source(headers)
    post = client.post("/api/posts", headers=headers, json={
        "source_id": origin["id"],
        "external_post_id": "schedule-" + uuid.uuid4().hex,
        "original_content": "Not yet approved",
        "source_url": "https://example.com/post",
        "original_publication_date": datetime.now(timezone.utc).isoformat(),
    }).json()
    session = SessionLocal()
    try:
        page = Page(external_id="page-" + uuid.uuid4().hex, name="Test Page", is_connected=True)
        session.add(page)
        session.commit()
        session.refresh(page)
        page_id = str(page.id)
    finally:
        session.close()
    response = client.post("/api/schedule", headers=headers, json={
        "post_id": post["id"],
        "page_id": page_id,
        "scheduled_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
    })
    assert response.status_code == 409


def test_source_text_cannot_be_approved_until_it_is_rewritten():
    headers = account()
    origin = source(headers)
    original = "The same source text must never be approved for reposting."
    post = client.post("/api/posts", headers=headers, json={
        "source_id": origin["id"],
        "external_post_id": "no-verbatim-" + uuid.uuid4().hex,
        "original_content": original,
        "source_url": "https://example.com/post",
        "original_publication_date": datetime.now(timezone.utc).isoformat(),
    }).json()

    assert client.post(f"/api/posts/{post['id']}/submit-review", headers=headers).status_code == 200
    rejected = client.post(f"/api/approvals/{post['id']}/approve", headers=headers, json={})
    assert rejected.status_code == 409
    assert "Rewrite the source content" in rejected.json()["error"]["message"]

    edited = client.patch(f"/api/posts/{post['id']}", headers=headers, json={
        "edited_content": "Prepare a fresh, independently written update for your own audience.",
        "hashtags": [],
        "expected_version": 0,
    })
    assert edited.status_code == 200
    assert client.post(f"/api/posts/{post['id']}/submit-review", headers=headers).status_code == 200
    approved = client.post(f"/api/approvals/{post['id']}/approve", headers=headers, json={})
    assert approved.status_code == 200
