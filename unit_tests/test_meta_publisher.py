import asyncio
import json
from urllib.parse import parse_qs

import httpx

import pytest

from app.integrations.meta import MetaAPIError, MetaGraphClient, MetaGraphPublisher, PublishMedia


def test_single_photo_uses_page_photos_edge_and_requires_meta_post_id():
    requests = []

    async def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"id": "photo-id", "post_id": "page-post-id"})

    publisher = MetaGraphPublisher(MetaGraphClient(
        api_version="v27.0",
        transport=httpx.MockTransport(handler),
    ))
    result = asyncio.run(publisher.publish(
        "page-id",
        "private-page-token",
        "Photo caption",
        [PublishMedia("photo.jpg", "image/jpeg", b"jpeg-bytes")],
    ))

    assert result.facebook_post_id == "page-post-id"
    assert requests[0].method == "POST"
    assert requests[0].url.path == "/v27.0/page-id/photos"
    assert "private-page-token" not in str(requests[0].url)
    assert requests[0].headers["Authorization"] == "Bearer private-page-token"
    assert b"Photo caption" in requests[0].content
    assert b"jpeg-bytes" in requests[0].content


def test_single_photo_id_without_page_post_id_is_not_treated_as_published():
    async def handler(_request):
        return httpx.Response(200, json={"id": "photo-id"})

    publisher = MetaGraphPublisher(MetaGraphClient(
        api_version="v27.0",
        transport=httpx.MockTransport(handler),
    ))
    with pytest.raises(MetaAPIError) as error:
        asyncio.run(publisher.publish(
            "page-id",
            "private-page-token",
            "Photo caption",
            [PublishMedia("photo.jpg", "image/jpeg", b"jpeg-bytes")],
        ))

    assert error.value.code == "META_POST_ID_MISSING"
    assert error.value.ambiguous is True


def test_multiple_photos_are_uploaded_unpublished_then_attached_to_one_feed_post():
    requests = []

    async def handler(request):
        requests.append(request)
        if request.url.path.endswith("/photos"):
            photo_id = f"photo-{sum(item.url.path.endswith('/photos') for item in requests)}"
            return httpx.Response(200, json={"id": photo_id})
        return httpx.Response(200, json={"id": "page-post-id"})

    publisher = MetaGraphPublisher(MetaGraphClient(
        api_version="v27.0",
        transport=httpx.MockTransport(handler),
    ))
    result = asyncio.run(publisher.publish(
        "page-id",
        "private-page-token",
        "Album caption",
        [
            PublishMedia("one.jpg", "image/jpeg", b"jpeg-one"),
            PublishMedia("two.png", "image/png", b"png-two"),
        ],
    ))

    assert result.facebook_post_id == "page-post-id"
    assert [request.url.path for request in requests] == [
        "/v27.0/page-id/photos",
        "/v27.0/page-id/photos",
        "/v27.0/page-id/feed",
    ]
    assert b'name="published"\r\n\r\nfalse\r\n' in requests[0].content
    assert b'name="published"\r\n\r\nfalse\r\n' in requests[1].content
    final_data = parse_qs(requests[2].content.decode("utf-8"))
    assert json.loads(final_data["attached_media[0]"][0]) == {"media_fbid": "photo-1"}
    assert json.loads(final_data["attached_media[1]"][0]) == {"media_fbid": "photo-2"}
    assert final_data["message"] == ["Album caption"]


def test_publish_timeout_is_ambiguous_and_the_graph_client_does_not_replay_it():
    attempts = 0

    async def handler(_request):
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("response timed out")

    publisher = MetaGraphPublisher(MetaGraphClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(MetaAPIError) as error:
        asyncio.run(publisher.publish("page-id", "page-token", "Caption", []))

    assert attempts == 1
    assert error.value.ambiguous is True
    assert error.value.code == "META_TIMEOUT"


@pytest.mark.parametrize(
    ("mime_type", "size"),
    [("image/jpeg", 5 * 1024 * 1024), ("image/png", 2 * 1024 * 1024)],
)
def test_supported_photo_sizes_under_meta_ten_megabyte_limit_are_not_rejected(mime_type, size):
    async def handler(_request):
        return httpx.Response(200, json={"id": "photo-id", "post_id": "page-post-id"})

    publisher = MetaGraphPublisher(MetaGraphClient(transport=httpx.MockTransport(handler)))
    result = asyncio.run(publisher.publish(
        "page-id",
        "page-token",
        "Caption",
        [PublishMedia("large-photo", mime_type, b"x" * size)],
    ))

    assert result.facebook_post_id == "page-post-id"


def test_photo_over_ten_megabytes_is_rejected_before_network_request():
    requests = []

    async def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"id": "unexpected"})

    publisher = MetaGraphPublisher(MetaGraphClient(transport=httpx.MockTransport(handler)))
    with pytest.raises(ValueError, match="size limit"):
        asyncio.run(publisher.publish(
            "page-id",
            "page-token",
            "Caption",
            [PublishMedia("too-large.jpg", "image/jpeg", b"x" * (10 * 1024 * 1024 + 1))],
        ))
    assert requests == []
