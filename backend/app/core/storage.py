"""S3-compatible object storage (MinIO in development)."""

import threading
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, BinaryIO, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.core.config import get_settings

if TYPE_CHECKING:
    from mypy_boto3_s3 import S3Client


def _client(endpoint_url: str) -> "S3Client":
    settings = get_settings()
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
        region_name=settings.s3_region,
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            connect_timeout=2,
            read_timeout=30,
            retries={"max_attempts": 2},
        ),
    )


@lru_cache
def get_s3() -> "S3Client":
    """Client for server-side operations, addressed by the in-cluster endpoint."""
    return _client(get_settings().s3_endpoint_url)


@lru_cache
def get_public_s3() -> "S3Client":
    """Client used only to sign URLs that the browser will call."""
    return _client(get_settings().s3_public_endpoint_url)


def ensure_bucket() -> None:
    s3 = get_s3()
    bucket = get_settings().s3_bucket
    existing = {b["Name"] for b in s3.list_buckets().get("Buckets", []) if "Name" in b}
    if bucket not in existing:
        s3.create_bucket(Bucket=bucket)


@dataclass(frozen=True)
class PresignedPost:
    url: str
    fields: dict[str, str]


class ObjectStore(Protocol):
    """The few object-storage operations the app needs."""

    def presign_post(
        self, key: str, content_type: str, max_bytes: int, expires_in: int
    ) -> PresignedPost: ...

    def presign_get(self, key: str, filename: str, expires_in: int) -> str:
        """A short-lived URL the browser can download the object from."""

    def size(self, key: str) -> int | None:
        """Object size in bytes, or None if it doesn't exist."""

    def download(self, key: str, fileobj: BinaryIO) -> None: ...

    def upload(self, key: str, fileobj: BinaryIO, content_type: str) -> None: ...

    def open(self, key: str) -> Iterator[bytes]:
        """Stream an object's bytes; raises KeyError if it doesn't exist."""

    def delete(self, key: str) -> None: ...


class S3ObjectStore:
    def __init__(self) -> None:
        self.bucket = get_settings().s3_bucket

    def presign_post(
        self, key: str, content_type: str, max_bytes: int, expires_in: int
    ) -> PresignedPost:
        # A POST policy, unlike a presigned PUT, lets storage enforce the size limit.
        signed = get_public_s3().generate_presigned_post(
            Bucket=self.bucket,
            Key=key,
            Fields={"Content-Type": content_type},
            Conditions=[{"Content-Type": content_type}, ["content-length-range", 1, max_bytes]],
            ExpiresIn=expires_in,
        )
        return PresignedPost(url=signed["url"], fields=dict(signed["fields"]))

    def presign_get(self, key: str, filename: str, expires_in: int) -> str:
        safe = filename.replace('"', "")
        return get_public_s3().generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self.bucket,
                "Key": key,
                "ResponseContentDisposition": f'attachment; filename="{safe}"',
            },
            ExpiresIn=expires_in,
        )

    def size(self, key: str) -> int | None:
        try:
            return int(get_s3().head_object(Bucket=self.bucket, Key=key)["ContentLength"])
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise

    def download(self, key: str, fileobj: BinaryIO) -> None:
        get_s3().download_fileobj(self.bucket, key, fileobj)

    def upload(self, key: str, fileobj: BinaryIO, content_type: str) -> None:
        get_s3().upload_fileobj(fileobj, self.bucket, key, ExtraArgs={"ContentType": content_type})

    def open(self, key: str) -> Iterator[bytes]:
        try:
            body = get_s3().get_object(Bucket=self.bucket, Key=key)["Body"]
        except ClientError as exc:
            raise KeyError(key) from exc
        yield from body.iter_chunks(64 * 1024)

    def delete(self, key: str) -> None:
        get_s3().delete_object(Bucket=self.bucket, Key=key)


class MemoryObjectStore:
    """In-process store for tests (STORAGE_BACKEND=memory)."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self._lock = threading.Lock()

    def presign_post(
        self, key: str, content_type: str, max_bytes: int, expires_in: int
    ) -> PresignedPost:
        return PresignedPost(
            url="memory://upload", fields={"key": key, "Content-Type": content_type}
        )

    def presign_get(self, key: str, filename: str, expires_in: int) -> str:
        return f"memory://download/{key}"

    def put(self, key: str, data: bytes) -> None:
        with self._lock:
            self.objects[key] = data

    def size(self, key: str) -> int | None:
        data = self.objects.get(key)
        return None if data is None else len(data)

    def download(self, key: str, fileobj: BinaryIO) -> None:
        fileobj.write(self.objects[key])

    def upload(self, key: str, fileobj: BinaryIO, content_type: str) -> None:
        self.put(key, fileobj.read())

    def open(self, key: str) -> Iterator[bytes]:
        data = self.objects[key]
        for start in range(0, len(data), 64 * 1024):
            yield data[start : start + 64 * 1024]

    def delete(self, key: str) -> None:
        with self._lock:
            self.objects.pop(key, None)


@lru_cache
def get_object_store() -> ObjectStore:
    if get_settings().storage_backend == "memory":
        return MemoryObjectStore()
    return S3ObjectStore()
