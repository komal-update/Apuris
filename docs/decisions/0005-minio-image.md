# 0005: MinIO container image

**Status:** Accepted, pending maintainer review, 2026-11-28

## Context
The stack specifies MinIO for S3-compatible storage. MinIO no longer publishes
community container images: `minio/minio` is gone from Docker Hub and Quay requires
authentication.

## Decision
Default to `pgsty/minio:RELEASE.2026-08-04T00-00-00Z`, a pinned community build of
the MinIO source. Compose and CI read it from `MINIO_IMAGE`, so a team can switch to
its own mirror or build without code changes. The backend uses only the standard S3
API through boto3 (path-style addressing, SigV4), so any S3-compatible server works.

## Consequences
- Development and CI depend on a third-party image. It is pinned by tag and can be
  replaced with one variable.
- Options if this is unacceptable: build MinIO from source into our own registry, or
  switch to another S3-compatible server (for example SeaweedFS or Garage). The latter
  needs approval because it changes the agreed stack.
