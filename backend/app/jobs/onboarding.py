"""Background jobs for uploaded ticket history (run by the RQ worker).

Both jobs connect as the app role and bind the tenant from their arguments, so they
are subject to the same row-level security as the API.
"""

import csv
import logging
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import islice
from pathlib import Path
from typing import Any

from sqlalchemy import delete, insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_sync_sessionmaker
from app.core.storage import get_object_store
from app.core.tenancy import bind_tenant_sync
from app.models import DatasetUpload, HistoricalTicket
from app.services import ingest
from app.services.audit import Actor, record_sync
from app.services.departments import backfill_sync

logger = logging.getLogger("apuris.jobs.onboarding")


def rejected_key(upload: DatasetUpload) -> str:
    return f"{upload.file_key}.rejected.csv"


@contextmanager
def _tenant_session(tenant_id: str) -> Iterator[Session]:
    with get_sync_sessionmaker()() as db:
        bind_tenant_sync(db, uuid.UUID(tenant_id))
        yield db


@contextmanager
def _local_copy(file_key: str, suffix: str) -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="apuris-upload-") as tmp:
        path = Path(tmp) / f"source{suffix}"
        with path.open("wb") as fh:
            get_object_store().download(file_key, fh)
        yield path


def _fail(db: Session, upload: DatasetUpload, message: str) -> None:
    db.rollback()
    upload = db.get(DatasetUpload, upload.id) or upload
    upload.status = "failed"
    upload.validation_report = {**(upload.validation_report or {}), "error": message}
    db.commit()


def profile_upload(upload_id: str, tenant_id: str) -> None:
    """Detect encoding and delimiter, count rows, sample 20 and suggest a mapping."""
    with _tenant_session(tenant_id) as db:
        upload = db.get(DatasetUpload, uuid.UUID(upload_id))
        if upload is None:
            logger.warning("upload_missing", extra={"upload_id": upload_id})
            return
        try:
            file_type = ingest.file_type_for(upload.original_name)
            with _local_copy(upload.file_key, f".{file_type}") as path:
                result = ingest.profile(path, file_type)
        except ingest.IngestError as exc:
            _fail(db, upload, str(exc))
            return
        except Exception:
            logger.exception("profile_failed", extra={"upload_id": upload_id})
            _fail(db, upload, "We couldn't read this file. Check it opens in a spreadsheet app.")
            return
        upload.profile = result
        upload.row_count = result["row_count"]
        upload.column_mapping = upload.column_mapping or result["suggested_mapping"]
        upload.status = "needs_mapping"
        db.commit()
        logger.info("upload_profiled", extra={"upload_id": upload_id, "rows": upload.row_count})


def _date_samples(
    path: Path, file_type: ingest.FileType, mapping: dict[str, str]
) -> dict[str, list[Any]]:
    opened = ingest.open_table(path, file_type)
    columns = {
        t: opened.headers.index(c) for c, t in mapping.items() if t in ("created_at", "resolved_at")
    }
    samples: dict[str, list[Any]] = {t: [] for t in columns}
    for row in islice(opened.rows, 500):
        for target, index in columns.items():
            if index < len(row):
                samples[target].append(row[index])
    return samples


def import_upload(upload_id: str, tenant_id: str) -> None:
    """Apply the saved mapping and write historical_ticket rows in batches.

    Runs in one transaction that first deletes the upload's existing rows, so running it
    again replaces them (idempotent) and a failure leaves the previous import intact.
    """
    settings = get_settings()
    started = time.monotonic()
    with _tenant_session(tenant_id) as db:
        upload = db.get(DatasetUpload, uuid.UUID(upload_id))
        if upload is None or not upload.column_mapping:
            logger.warning("import_skipped", extra={"upload_id": upload_id})
            return
        tid = upload.tenant_id
        try:
            file_type = ingest.file_type_for(upload.original_name)
            with _local_copy(upload.file_key, f".{file_type}") as path:
                mapping = dict(upload.column_mapping)
                opened = ingest.open_table(path, file_type)
                problems = ingest.validate_mapping(opened.headers, mapping)
                if problems:
                    raise ingest.IngestError(" ".join(problems))
                validator = ingest.RowValidator(
                    opened.headers, mapping, _date_samples(path, file_type, mapping)
                )
                db.execute(delete(HistoricalTicket).where(HistoricalTicket.upload_id == upload.id))
                rejected_path = path.with_suffix(".rejected.csv")
                with rejected_path.open("w", newline="", encoding="utf-8") as rejected_fh:
                    writer = csv.writer(rejected_fh)
                    writer.writerow(ingest.rejected_csv_header(opened.headers))
                    batch: list[dict[str, Any]] = []
                    for item in validator.run(opened.rows):
                        if isinstance(item, ingest.Rejected):
                            ingest.write_rejected(writer, item)
                            continue
                        item["tenant_id"] = tid
                        item["upload_id"] = upload.id
                        item["id"] = uuid.uuid4()
                        batch.append(item)
                        if len(batch) >= settings.import_batch_size:
                            db.execute(insert(HistoricalTicket), batch)
                            batch = []
                    if batch:
                        db.execute(insert(HistoricalTicket), batch)
                if sum(validator.report.rejected.values()):
                    with rejected_path.open("rb") as fh:
                        get_object_store().upload(rejected_key(upload), fh, "text/csv")

            # Everything up to the commit stays inside the try, so any failure marks the
            # upload failed instead of leaving it "validating" with nothing running.
            backfill_sync(db, tid)
            report = validator.report.as_dict()
            report["took_seconds"] = round(time.monotonic() - started, 2)
            upload.validation_report = report
            upload.row_count = report["rows_total"]
            upload.status = "ready"
            record_sync(
                db,
                tenant_id=tid,
                actor=Actor.system(),
                action="onboarding.import_completed",
                entity="dataset_upload",
                entity_id=upload.id,
                diff={k: report[k] for k in ("rows_total", "rows_imported", "rows_rejected")},
            )
            db.commit()
        except ingest.IngestError as exc:
            _fail(db, upload, str(exc))
            return
        except Exception:
            logger.exception("import_failed", extra={"upload_id": upload_id})
            _fail(db, upload, "The import stopped unexpectedly. Try again, or contact support.")
            return
        logger.info("upload_imported", extra={"upload_id": upload_id, **report["unknown_priority"]})
