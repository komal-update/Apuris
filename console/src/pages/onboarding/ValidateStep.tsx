import { unwrap } from "@apuris/api-client";
import { Badge, Button, Card, Table, useToast } from "@apuris/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";

import { api } from "../../api";
import { errorMessage } from "../../lib/forms";
import { useStateChange, type Upload } from "./data";
import styles from "./Onboarding.module.css";

interface Report {
  rows_total: number;
  rows_imported: number;
  rows_rejected: number;
  empty_text: number;
  unparseable_dates: number;
  duplicates: number;
  unknown_priority: { count: number; values: Record<string, number> };
  departments: { value: string; count: number }[];
  took_seconds?: number;
}

type Reason = "empty_text" | "unparseable_date" | "duplicate";

async function downloadRejected(upload: Upload, reason?: Reason) {
  const { data, response } = await api.GET("/api/v1/onboarding/uploads/{upload_id}/rejected.csv", {
    params: { path: { upload_id: upload.id }, query: reason ? { reason } : {} },
    parseAs: "blob",
  });
  if (!response.ok || !data) throw new Error("No rejected rows to download.");
  const url = URL.createObjectURL(data as Blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `rejected-${reason ?? "all"}.csv`;
  link.click();
  URL.revokeObjectURL(url);
}

export function ValidateStep({ upload, canEdit }: { upload: Upload; canEdit: boolean }) {
  const toast = useToast();
  const queryClient = useQueryClient();
  const advance = useStateChange();
  const report = upload.status === "ready" ? (upload.validation_report as unknown as Report) : null;
  const running = upload.status === "validating";

  const start = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/api/v1/onboarding/uploads/{upload_id}/import", {
          params: { path: { upload_id: upload.id } },
        }),
      ),
    onSuccess: () =>
      void queryClient.invalidateQueries({ queryKey: ["onboarding", "upload", upload.id] }),
    onError: (error) =>
      toast.push({
        title: "Couldn't start the import",
        description: errorMessage(error),
        tone: "crit",
      }),
  });
  const download = (reason?: Reason) =>
    downloadRejected(upload, reason).catch((error: unknown) =>
      toast.push({ title: "Download failed", description: errorMessage(error), tone: "crit" }),
    );

  return (
    <div className={styles.stepBody}>
      <Card
        title="Validate and import"
        description="We check every row, skip ones we can't use, and import the rest. Running it again replaces this file's tickets."
        actions={
          canEdit && (
            <Button
              variant={report ? "secondary" : "primary"}
              loading={running || start.isPending}
              onClick={() => start.mutate()}
            >
              {report ? "Re-run import" : "Start import"}
            </Button>
          )
        }
      >
        <div aria-live="polite">
          {running && <p role="status">Importing {upload.row_count?.toLocaleString()} rows…</p>}
          {upload.status === "failed" && (
            <p className={styles.problems} role="alert">
              {String(upload.validation_report?.error ?? "The import failed.")}
            </p>
          )}
          {!report && !running && upload.status !== "failed" && (
            <p className={styles.muted}>Start the import to see the validation report.</p>
          )}
        </div>
        {report && (
          <div className={styles.stepBody}>
            <div className={styles.stats}>
              <Stat label="Rows in file" value={report.rows_total} />
              <Stat label="Imported" value={report.rows_imported} />
              <Stat label="Empty text" value={report.empty_text} />
              <Stat label="Unparseable dates" value={report.unparseable_dates} />
              <Stat label="Duplicates" value={report.duplicates} />
              <Stat label="Unknown priority" value={report.unknown_priority.count} />
            </div>
            {report.rows_rejected > 0 && (
              <div className={styles.footer}>
                <span className={styles.muted}>Download the rows we skipped:</span>
                <div className={styles.chips}>
                  <Button size="sm" variant="secondary" onClick={() => void download()}>
                    All rejected rows
                  </Button>
                  {report.empty_text > 0 && (
                    <Button size="sm" variant="ghost" onClick={() => void download("empty_text")}>
                      Empty text
                    </Button>
                  )}
                  {report.unparseable_dates > 0 && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => void download("unparseable_date")}
                    >
                      Bad dates
                    </Button>
                  )}
                  {report.duplicates > 0 && (
                    <Button size="sm" variant="ghost" onClick={() => void download("duplicate")}>
                      Duplicates
                    </Button>
                  )}
                </div>
              </div>
            )}
            {report.unknown_priority.count > 0 && (
              <p className={styles.muted}>
                Priority values we didn&apos;t recognise (imported without a priority):{" "}
                {Object.entries(report.unknown_priority.values)
                  .map(([value, count]) => `${value} (${count})`)
                  .join(", ")}
              </p>
            )}
            <Table
              caption={`Department values found (${report.departments.length})`}
              columns={[
                { key: "value", header: "Value in file" },
                {
                  key: "count",
                  header: "Tickets",
                  align: "right",
                  render: (r) => r.count.toLocaleString(),
                },
              ]}
              rows={report.departments}
              rowKey={(r) => r.value}
              empty="This file has no department column."
            />
          </div>
        )}
      </Card>
      <div className={styles.footer}>
        <Button variant="ghost" onClick={() => advance.mutate({ current_step: "map" })}>
          Back
        </Button>
        {canEdit && (
          <Button
            disabled={!report}
            loading={advance.isPending}
            onClick={() => advance.mutate({ complete_step: "validate" })}
          >
            Continue to departments
          </Button>
        )}
      </div>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: number }) {
  return (
    <div className={styles.stat}>
      <span className={styles.statValue}>{value.toLocaleString()}</span>
      <span className={styles.small}>{label}</span>
      {label === "Imported" && <Badge tone="good">ready</Badge>}
    </div>
  );
}
