"""Offline training entry point for already-labelled, text-free SLA snapshots."""

import argparse
import io
import json
import uuid
from datetime import UTC, datetime, timedelta

import joblib  # type: ignore[import-untyped]
from apuris_ml.sla import RISK_FEATURES, train_risk_models
from sqlalchemy import select

from app.core.db import get_sync_sessionmaker
from app.core.storage import get_object_store
from app.core.tenancy import bind_tenant_sync
from app.models import MLModel, ModelVersion, SlaSnapshot, Ticket


def train_sla_risk(tenant_id_raw: str) -> dict[str, object]:
    """Fit and register the best calibrated model; this is an explicit offline job."""
    tenant_id = uuid.UUID(tenant_id_raw)
    with get_sync_sessionmaker()() as db:
        bind_tenant_sync(db, tenant_id)
        rows = db.execute(
            select(SlaSnapshot, Ticket.created_at)
            .join(Ticket, Ticket.id == SlaSnapshot.ticket_id)
            .where(SlaSnapshot.breached.is_not(None))
            .order_by(Ticket.created_at, SlaSnapshot.slot_at)
        ).all()
        samples = [
            {
                **snapshot.features,
                "at": snapshot.slot_at,
                "ticket_at": ticket_at,
                "ticket_id": str(snapshot.ticket_id),
                "deadline": snapshot.slot_at
                + timedelta(minutes=float(snapshot.features.get("minutes_remaining", 0))),
                "breached": bool(snapshot.breached),
            }
            for snapshot, ticket_at in rows
        ]
        if len(samples) < 100:
            return {"status": "insufficient_data", "snapshots": len(samples)}
        candidates = train_risk_models(samples)
        strategy, chosen = max(
            candidates.items(), key=lambda item: float(item[1]["metrics"].get("auc", 0))
        )
        model = db.execute(
            select(MLModel).where(MLModel.tenant_id == tenant_id, MLModel.task == "sla_risk")
        ).scalar_one_or_none()
        if model is None:
            model = MLModel(tenant_id=tenant_id, task="sla_risk", strategy=strategy)
            db.add(model)
            db.flush()
        previous = list(
            db.execute(select(ModelVersion).where(ModelVersion.model_id == model.id)).scalars()
        )
        for version in previous:
            version.is_live = False
        version_name = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
        artifact_key = f"ml-artifacts/tenants/{tenant_id}/sla_risk/{version_name}-{uuid.uuid4().hex[:8]}.joblib"
        artifact = io.BytesIO()
        joblib.dump(chosen["model"], artifact, compress=3)
        get_object_store().upload(
            artifact_key, io.BytesIO(artifact.getvalue()), "application/octet-stream"
        )
        model.strategy = strategy
        version = ModelVersion(
            model_id=model.id,
            tenant_id=tenant_id,
            version=version_name,
            artifact_uri=artifact_key,
            metrics=chosen["metrics"],
            data_snapshot={
                "snapshots": len(samples),
                "ticket_count": len({row["ticket_id"] for row in samples}),
                "features": list(RISK_FEATURES),
                "first_ticket_at": min(row["ticket_at"] for row in samples).isoformat(),
                "last_ticket_at": max(row["ticket_at"] for row in samples).isoformat(),
            },
            is_live=True,
        )
        db.add(version)
        db.commit()
        return {"status": "trained", "strategy": strategy, "metrics": chosen["metrics"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Train a calibrated SLA risk model")
    parser.add_argument("tenant_id", help="Tenant UUID with labelled SLA snapshots")
    print(json.dumps(train_sla_risk(parser.parse_args().tenant_id), default=str, indent=2))
