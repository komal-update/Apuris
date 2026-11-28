import io
import uuid

import httpx
import pytest

from app.core import jobs
from app.core.config import get_settings
from app.core.storage import MemoryObjectStore, S3ObjectStore


def test_memory_store_round_trip():
    store = MemoryObjectStore()
    store.upload("a/b.csv", io.BytesIO(b"x" * 70_000), "text/csv")
    assert store.size("a/b.csv") == 70_000
    assert store.size("missing") is None
    assert b"".join(store.open("a/b.csv")) == b"x" * 70_000
    out = io.BytesIO()
    store.download("a/b.csv", out)
    assert out.getvalue() == b"x" * 70_000
    store.delete("a/b.csv")
    with pytest.raises(KeyError):
        list(store.open("a/b.csv"))


async def test_enqueue_uses_rq_when_async(monkeypatch):
    calls = []

    class FakeJob:
        id = "job-1"

    class FakeQueue:
        def enqueue(self, func, *args, **kwargs):
            calls.append((func.__name__, args, kwargs["job_timeout"]))
            return FakeJob()

    import app.worker

    monkeypatch.setattr(get_settings(), "jobs_async", True)
    monkeypatch.setattr(app.worker, "get_queue", lambda: FakeQueue())

    def some_job(a, b):
        raise AssertionError("must not run inline")

    await jobs.enqueue(some_job, "x", "y")
    assert calls == [("some_job", ("x", "y"), 900)]


@pytest.mark.services
def test_s3_presigned_post_round_trip():
    """Runs where MinIO is reachable (docker compose, CI): the browser upload path."""
    from app.core.storage import ensure_bucket

    ensure_bucket()
    store = S3ObjectStore()
    key = f"tests/{uuid.uuid4().hex}/t.csv"
    post = store.presign_post(key, "text/csv", 1024, 60)
    # The URL names the browser-facing host; inside docker compose MinIO is only
    # reachable at the internal endpoint. A POST policy's signature doesn't cover the host.
    settings = get_settings()
    url = post.url.replace(settings.s3_public_endpoint_url, settings.s3_endpoint_url, 1)
    resp = httpx.post(url, data=post.fields, files={"file": ("t.csv", b"a,b\n1,2\n", "text/csv")})
    assert resp.status_code in (200, 204), resp.text
    assert store.size(key) == 8
    assert b"".join(store.open(key)) == b"a,b\n1,2\n"
    too_big = httpx.post(url, data=post.fields, files={"file": ("t.csv", b"x" * 2048, "text/csv")})
    assert too_big.status_code == 400  # the policy's content-length-range
    store.delete(key)
    assert store.size(key) is None
