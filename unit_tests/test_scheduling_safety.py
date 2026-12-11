from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.services.scheduling import (
    _ensure_destination_is_not_source,
    _is_source_page_destination,
    source_text_is_unedited,
)


def test_schedule_rejects_the_facebook_page_used_as_its_source():
    source = SimpleNamespace(
        source_type="facebook_page",
        access_method="meta_graph_api",
        external_id="123456789",
        source_url="https://www.facebook.com/example",
    )
    db = Mock()
    db.get.return_value = source
    post = SimpleNamespace(source_id="source-id")
    page = SimpleNamespace(external_id="123456789")

    assert _is_source_page_destination(db, post, page)
    with pytest.raises(ValueError, match="cannot be the Facebook Page used as this post's source"):
        _ensure_destination_is_not_source(db, post, page)


def test_external_meta_page_source_is_detected_from_profile_id_url():
    source = SimpleNamespace(
        source_type="external",
        access_method="meta_graph_api",
        external_id=None,
        source_url="https://www.facebook.com/profile.php?id=987654321",
    )
    db = Mock()
    db.get.return_value = source

    assert _is_source_page_destination(db, SimpleNamespace(source_id="source-id"), SimpleNamespace(external_id="987654321"))


def test_non_facebook_manual_source_does_not_block_an_unrelated_page():
    source = SimpleNamespace(
        source_type="external",
        access_method="manual_import",
        external_id="123456789",
        source_url="https://example.com/source",
    )
    db = Mock()
    db.get.return_value = source

    assert not _is_source_page_destination(db, SimpleNamespace(source_id="source-id"), SimpleNamespace(external_id="123456789"))


@pytest.mark.parametrize(
    ("original", "edited", "blocked"),
    [
        ("Source caption", None, True),
        (" Source   caption ", "source caption", True),
        ("Source caption", "A clearly rewritten caption", False),
        ("", None, False),
    ],
)
def test_source_text_must_be_rewritten_before_it_can_be_scheduled(original, edited, blocked):
    assert source_text_is_unedited(original, edited) is blocked
