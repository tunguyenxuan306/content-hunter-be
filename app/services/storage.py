import io
import uuid
import warnings
from pathlib import Path
from urllib.parse import urlsplit
import boto3
from botocore.exceptions import BotoCoreError, ClientError
from PIL import Image, ImageOps, UnidentifiedImageError
from ..core.config import settings

ALLOWED_FORMATS = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "WEBP": ("image/webp", ".webp"),
}


class PersistentStorageUnavailable(RuntimeError):
    """Production must not silently put user media on an ephemeral local disk."""


def inspect_image(data: bytes, declared_type: str) -> tuple[str, str, int, int, bytes]:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(data))
            if image.width * image.height > 40000000:
                raise ValueError("Image dimensions exceed the supported limit")
            image.verify()
            image = Image.open(io.BytesIO(data))
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("File is not a valid supported image") from exc
    details = ALLOWED_FORMATS.get(image.format or "")
    if not details or declared_type.lower() != details[0]:
        raise ValueError("Only JPEG, PNG, and WebP images with matching MIME types are accepted")
    # Apply EXIF orientation before recording dimensions or generating previews.
    image = ImageOps.exif_transpose(image)
    width, height = image.size
    image.thumbnail((480, 480))
    thumbnail = io.BytesIO()
    # Preserve transparent PNG/WebP previews instead of turning transparent
    # pixels into black when converting to RGB.
    if image.mode in {"RGBA", "LA"} or (image.mode == "P" and "transparency" in image.info):
        image.convert("RGBA").save(thumbnail, format="WEBP", quality=82, method=6)
    else:
        image.convert("RGB").save(thumbnail, format="WEBP", quality=82, method=6)
    return details[0], details[1], width, height, thumbnail.getvalue()


def inspect_media(data: bytes, declared_type: str) -> tuple[str, str, int, int, bytes]:
    """Validate supported images and common video containers without executing them."""
    if declared_type.lower().startswith("image/"):
        return inspect_image(data, declared_type)
    video_types = {
        "video/mp4": (".mp4", (b"ftyp",)),
        "video/quicktime": (".mov", (b"ftyp",)),
        "video/webm": (".webm", (b"\x1a\x45\xdf\xa3",)),
    }
    details = video_types.get(declared_type.lower())
    if not details:
        raise ValueError("Only JPEG, PNG, WebP, MP4, MOV, and WebM files are accepted")
    extension, signatures = details
    valid = (data[4:8] in signatures) if declared_type.lower() in {"video/mp4", "video/quicktime"} else data.startswith(signatures[0])
    if not valid:
        raise ValueError("Video file signature does not match its MIME type")
    return declared_type.lower(), extension, 0, 0, b""


def _client():
    # Prefer private local storage during development when S3 is not fully
    # configured. This prevents boto3 from raising NoCredentialsError on upload.
    if not settings.s3_bucket:
        if settings.environment.lower() in {"prod", "production"}:
            raise PersistentStorageUnavailable("Persistent media storage is not configured.")
        return None
    if settings.s3_endpoint_url:
        endpoint = urlsplit(settings.s3_endpoint_url)
        if endpoint.scheme != "https" or not endpoint.netloc:
            raise PersistentStorageUnavailable("S3-compatible storage requires a valid HTTPS endpoint.")
        if not settings.s3_region:
            raise PersistentStorageUnavailable("S3-compatible storage region is not configured.")
    if settings.s3_endpoint_url and not (settings.s3_access_key and settings.s3_secret_key):
        if settings.environment.lower() in {"prod", "production"}:
            raise PersistentStorageUnavailable("S3-compatible storage credentials are incomplete.")
        warnings.warn("S3 endpoint has no credentials; using local media storage.", RuntimeWarning)
        return None
    if not settings.s3_endpoint_url and not (settings.s3_access_key and settings.s3_secret_key):
        if settings.environment.lower() in {"development", "dev", "test"}:
            warnings.warn("S3 bucket has no explicit credentials; using local media storage.", RuntimeWarning)
            return None
        raise PersistentStorageUnavailable("Persistent media storage credentials are not configured.")
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url or None,
        region_name=settings.s3_region or None,
        aws_access_key_id=settings.s3_access_key or None,
        aws_secret_access_key=settings.s3_secret_key or None,
    )


def save_media(data: bytes, content_type: str, thumbnail: bytes) -> tuple[str, str]:
    asset_id = uuid.uuid4().hex
    extension = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm"}[content_type]
    object_key = f"media/{asset_id}{extension}"
    thumbnail_key = f"media/{asset_id}.thumb.webp"
    client = _client()
    if client:
        try:
            client.put_object(Bucket=settings.s3_bucket, Key=object_key, Body=data, ContentType=content_type)
            if thumbnail:
                client.put_object(Bucket=settings.s3_bucket, Key=thumbnail_key, Body=thumbnail, ContentType="image/webp")
        except (BotoCoreError, ClientError) as exc:
            for key in (object_key, thumbnail_key):
                try:
                    client.delete_object(Bucket=settings.s3_bucket, Key=key)
                except (BotoCoreError, ClientError):
                    pass
            raise PersistentStorageUnavailable("Persistent media storage request failed.") from exc
    else:
        root = Path(settings.media_storage_path).resolve()
        original_path = (root / object_key).resolve()
        thumb_path = (root / thumbnail_key).resolve()
        if root not in original_path.parents or root not in thumb_path.parents:
            raise ValueError("Invalid media object key")
        original_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            original_path.write_bytes(data)
            if thumbnail:
                thumb_path.write_bytes(thumbnail)
        except OSError:
            original_path.unlink(missing_ok=True)
            thumb_path.unlink(missing_ok=True)
            raise
    return object_key, thumbnail_key


def read_media(object_key: str) -> bytes:
    client = _client()
    if client:
        try:
            result = client.get_object(Bucket=settings.s3_bucket, Key=object_key)
            return result["Body"].read()
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code")
            if code in {"NoSuchKey", "404", "NotFound"}:
                raise FileNotFoundError(object_key) from exc
            raise PersistentStorageUnavailable("Persistent media storage request failed.") from exc
        except BotoCoreError as exc:
            raise PersistentStorageUnavailable("Persistent media storage request failed.") from exc
    path = (Path(settings.media_storage_path).resolve() / object_key).resolve()
    if Path(settings.media_storage_path).resolve() not in path.parents:
        raise FileNotFoundError(object_key)
    return path.read_bytes()


def delete_media_objects(*keys: str) -> None:
    client = _client()
    for key in keys:
        if not key:
            continue
        if client:
            try:
                client.delete_object(Bucket=settings.s3_bucket, Key=key)
            except (BotoCoreError, ClientError) as exc:
                raise PersistentStorageUnavailable("Persistent media storage request failed.") from exc
        else:
            path = (Path(settings.media_storage_path).resolve() / key).resolve()
            if Path(settings.media_storage_path).resolve() in path.parents:
                path.unlink(missing_ok=True)
