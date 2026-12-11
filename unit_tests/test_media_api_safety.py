from types import SimpleNamespace
from unittest.mock import Mock
import uuid

import pytest
from fastapi import HTTPException

from app.api import media as media_api
from app.services.storage import PersistentStorageUnavailable


def asset(*, is_deleted=False):
    return SimpleNamespace(
        id=uuid.uuid4(),
        post_id=None,
        object_key="media/original.png",
        thumbnail_key="media/thumb.webp",
        is_deleted=is_deleted,
    )


def test_media_delete_commits_tombstone_before_removing_objects(monkeypatch):
    row = asset()
    db = Mock()
    observed = []
    monkeypatch.setattr(media_api, "require_owned_record", lambda *_args: row)

    def remove_objects(*keys):
        observed.append((keys, row.is_deleted, db.commit.call_count))

    monkeypatch.setattr(media_api, "delete_media_objects", remove_objects)

    media_api.delete_media(row.id, db, SimpleNamespace(id="owner"))

    assert observed == [((row.object_key, row.thumbnail_key), True, 1)]


def test_failed_object_delete_keeps_retryable_soft_deleted_asset(monkeypatch):
    row = asset()
    db = Mock()
    monkeypatch.setattr(media_api, "require_owned_record", lambda *_args: row)
    delete = Mock(side_effect=PersistentStorageUnavailable("mock storage failure"))
    monkeypatch.setattr(media_api, "delete_media_objects", delete)

    with pytest.raises(HTTPException) as error:
        media_api.delete_media(row.id, db, SimpleNamespace(id="owner"))

    assert error.value.status_code == 503
    assert row.is_deleted is True
    db.commit.assert_called_once()

    delete.side_effect = None
    media_api.delete_media(row.id, db, SimpleNamespace(id="owner"))
    assert delete.call_count == 2
    db.commit.assert_called_once()


@pytest.mark.parametrize("endpoint", [media_api.get_media_file, media_api.update_media])
def test_soft_deleted_media_cannot_be_read_or_modified(monkeypatch, endpoint):
    row = asset(is_deleted=True)
    monkeypatch.setattr(media_api, "require_owned_record", lambda *_args: row)
    with pytest.raises(HTTPException) as error:
        if endpoint is media_api.get_media_file:
            endpoint(row.id, "file", Mock(), SimpleNamespace(id="owner"))
        else:
            endpoint(row.id, SimpleNamespace(model_fields_set={}), Mock(), SimpleNamespace(id="owner"))
    assert error.value.status_code == 404
