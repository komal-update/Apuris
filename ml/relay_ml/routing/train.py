"""Run a tenant routing fit directly: `python -m relay_ml.routing.train --tenant tunewave`."""

import argparse
import uuid

from app.core.config import get_settings  # type: ignore[import-not-found]
from app.core.db import get_sync_sessionmaker  # type: ignore[import-not-found]
from app.core.tenancy import bind_tenant_sync  # type: ignore[import-not-found]
from app.jobs.routing import train_routing  # type: ignore[import-not-found]
from app.models import JobRun, Tenant  # type: ignore[import-not-found]
from sqlalchemy import create_engine, select


def main() -> None:
    parser = argparse.ArgumentParser(description="Train routing classifiers for one Relay tenant")
    parser.add_argument("--tenant", required=True, help="Workspace slug")
    args = parser.parse_args()
    settings = get_settings()
    with create_engine(settings.migration_database_url).connect() as connection:
        tenant_id = connection.execute(
            select(Tenant.id).where(Tenant.slug == args.tenant)
        ).scalar_one_or_none()
    if tenant_id is None:
        raise SystemExit(f"Unknown tenant: {args.tenant}")
    job_id = uuid.uuid4()
    with get_sync_sessionmaker()() as db:
        bind_tenant_sync(db, tenant_id)
        db.add(
            JobRun(
                id=job_id,
                tenant_id=tenant_id,
                kind="routing_train",
                status="queued",
                stage="queued",
                progress=0,
            )
        )
        db.commit()
    train_routing(str(job_id), str(tenant_id))
    with get_sync_sessionmaker()() as db:
        bind_tenant_sync(db, tenant_id)
        job = db.get(JobRun, job_id)
        if job and job.status == "succeeded":
            print(job.result)
        else:
            raise SystemExit(job.error if job else "Routing training failed")


if __name__ == "__main__":
    main()
