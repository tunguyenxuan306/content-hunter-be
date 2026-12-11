import io

import pytest

from app.core.config import settings
from app.services import storage


class FakeS3Client:
    def __init__(self):
        self.calls = []

    def put_object(self, **kwargs):
        self.calls.append(("put_object", kwargs))

    def get_object(self, **kwargs):
        self.calls.append(("get_object", kwargs))
        return {"Body": io.BytesIO(b"stored media")}

    def delete_object(self, **kwargs):
        self.calls.append(("delete_object", kwargs))


def test_b2_uses_configured_s3_endpoint_region_and_bucket(monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "s3_bucket", "content-hunter-media")
    monkeypatch.setattr(settings, "s3_endpoint_url", "https://s3.us-west-004.backblazeb2.com")
    monkeypatch.setattr(settings, "s3_region", "us-west-004")
    monkeypatch.setattr(settings, "s3_access_key", "mock-key-id")
    monkeypatch.setattr(settings, "s3_secret_key", "mock-application-key")
    fake = FakeS3Client()
    captured = {}

    def make_client(service, **kwargs):
        captured.update(service=service, **kwargs)
        return fake

    monkeypatch.setattr(storage.boto3, "client", make_client)

    assert storage._client() is fake
    assert captured == {
        "service": "s3",
        "endpoint_url": "https://s3.us-west-004.backblazeb2.com",
        "region_name": "us-west-004",
        "aws_access_key_id": "mock-key-id",
        "aws_secret_access_key": "mock-application-key",
    }


def test_s3_upload_download_and_delete_use_configured_bucket(monkeypatch):
    monkeypatch.setattr(settings, "s3_bucket", "content-hunter-media")
    fake = FakeS3Client()
    monkeypatch.setattr(storage, "_client", lambda: fake)

    object_key, thumbnail_key = storage.save_media(b"original", "image/png", b"thumbnail")
    assert storage.read_media(object_key) == b"stored media"
    storage.delete_media_objects(object_key, thumbnail_key)

    assert [method for method, _ in fake.calls] == [
        "put_object", "put_object", "get_object", "delete_object", "delete_object"
    ]
    assert all(call["Bucket"] == "content-hunter-media" for _, call in fake.calls)
    assert fake.calls[0][1]["Key"] == object_key
    assert fake.calls[1][1]["Key"] == thumbnail_key
    assert fake.calls[2][1]["Key"] == object_key


@pytest.mark.parametrize(
    ("endpoint", "region"),
    [("http://s3.us-west-004.backblazeb2.com", "us-west-004"),
     ("https://s3.us-west-004.backblazeb2.com", "")],
)
def test_production_s3_rejects_non_https_or_missing_region(monkeypatch, endpoint, region):
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "s3_bucket", "content-hunter-media")
    monkeypatch.setattr(settings, "s3_endpoint_url", endpoint)
    monkeypatch.setattr(settings, "s3_region", region)

    with pytest.raises(storage.PersistentStorageUnavailable):
        storage._client()
