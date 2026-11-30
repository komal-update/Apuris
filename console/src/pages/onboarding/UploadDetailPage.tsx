import { ApiError } from "@apuris/api-client";
import { Badge, Card, EmptyState } from "@apuris/ui";
import { Link, useParams } from "react-router-dom";

import { errorMessage } from "../../lib/forms";
import pageStyles from "../Page.module.css";
import { useUpload } from "./data";
import styles from "./Onboarding.module.css";

const TONES = {
  ready: "good",
  failed: "crit",
  needs_mapping: "warn",
  uploaded: "neutral",
  validating: "neutral",
} as const;

/** A single upload by ID, e.g. linked from the audit log. */
export function UploadDetailPage() {
  const { uploadId = "" } = useParams();
  const upload = useUpload(uploadId);
  if (upload.isPending) return <p role="status">Loading…</p>;
  if (upload.isError) {
    const missing = upload.error instanceof ApiError && upload.error.status === 404;
    return (
      <Card>
        <EmptyState
          title={missing ? "Upload not found" : "Couldn't load this upload"}
          description={
            missing
              ? "It doesn't exist, or it belongs to another workspace."
              : errorMessage(upload.error)
          }
          action={<Link to="/onboarding">Back to onboarding</Link>}
        />
      </Card>
    );
  }
  const u = upload.data;
  const report = (u.validation_report ?? {}) as Record<string, unknown>;
  return (
    <div className={pageStyles.page}>
      <header className={pageStyles.header}>
        <div>
          <h1>{u.original_name}</h1>
          <p>Uploaded {new Date(u.created_at).toLocaleString()}</p>
        </div>
        <Badge tone={TONES[u.status]}>{u.status.replace("_", " ")}</Badge>
      </header>
      <Card title="Summary">
        <div className={styles.stats}>
          <div className={styles.stat}>
            <span className={styles.statValue}>{(u.row_count ?? 0).toLocaleString()}</span>
            <span className={styles.small}>Rows</span>
          </div>
          {typeof report.rows_imported === "number" && (
            <div className={styles.stat}>
              <span className={styles.statValue}>{report.rows_imported.toLocaleString()}</span>
              <span className={styles.small}>Imported</span>
            </div>
          )}
        </div>
      </Card>
      <Link to="/onboarding">Back to onboarding</Link>
    </div>
  );
}
