"""S3-compatible object storage (MinIO in development)."""

from functools import lru_cache
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config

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
