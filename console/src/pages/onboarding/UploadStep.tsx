import { unwrap } from "@apuris/api-client";
import { Badge, Button, Card, FileDropzone, useToast } from "@apuris/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api } from "../../api";
import { errorMessage } from "../../lib/forms";
import { stateKey, useStateChange, useUpload, type OnboardingState } from "./data";
import styles from "./Onboarding.module.css";
import { uploadToStorage } from "./storageUpload";

const MAX_BYTES = 100 * 1024 * 1024;

function formatBytes(bytes: number) {
  return bytes >= 1024 * 1024
    ? `${(bytes / (1024 * 1024)).toFixed(1)} MB`
    : `${Math.ceil(bytes / 1024)} KB`;
}

export function UploadStep({ state, canEdit }: { state: OnboardingState; canEdit: boolean }) {
  const toast = useToast();
  const queryClient = useQueryClient();
  const [progress, setProgress] = useState<number | null>(null);
  const [showTemplates, setShowTemplates] = useState(false);
  const upload = useUpload(state.active_upload_id);
  const advance = useStateChange();

  const send = useMutation({
    mutationFn: async (file: File) => {
      setProgress(0);
      const presigned = unwrap(
        await api.POST("/api/v1/onboarding/uploads/presign", {
          body: { filename: file.name, size_bytes: file.size },
        }),
      );
      await uploadToStorage(presigned, file, setProgress);
      return unwrap(
        await api.POST("/api/v1/onboarding/uploads", {
          body: { file_key: presigned.file_key, original_name: file.name },
        }),
      );
    },
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: stateKey }),
    onError: (error) =>
      toast.push({ title: "Upload failed", description: errorMessage(error), tone: "crit" }),
    onSettled: () => setProgress(null),
  });

  const current = upload.data;
  const reading = current?.status === "uploaded";
  const ready = current && current.profile && current.status !== "failed";

  return (
    <div className={styles.stepBody}>
      <Card
        title="Upload your past tickets"
        description="A CSV or Excel export from your current helpdesk. We'll read it and suggest how its columns map to Apuris."
      >
        <div className={styles.stepBody}>
          {canEdit && (
            <FileDropzone
              label="Drop your ticket export here"
              hint="CSV or XLSX, up to 100 MB"
              accept=".csv,.xlsx"
              maxSizeBytes={MAX_BYTES}
              disabled={send.isPending}
              onFileSelected={(file) => send.mutate(file)}
            />
          )}
          {progress !== null && (
            <div>
              <p className={styles.small} id="upload-progress-label">
                Uploading… {Math.round(progress * 100)}%
              </p>
              <div
                className={styles.progress}
                role="progressbar"
                aria-labelledby="upload-progress-label"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={Math.round(progress * 100)}
              >
                <div className={styles.progressBar} style={{ width: `${progress * 100}%` }} />
              </div>
            </div>
          )}
          {current && (
            <div className={styles.footer} aria-live="polite">
              <div>
                <strong>{current.original_name}</strong>{" "}
                <span className={styles.muted}>{formatBytes(current.size_bytes)}</span>
              </div>
              {reading ? (
                <Badge>Reading file…</Badge>
              ) : current.status === "failed" ? (
                <Badge tone="crit">Couldn&apos;t read file</Badge>
              ) : (
                <Badge tone="good">{current.row_count?.toLocaleString()} tickets found</Badge>
              )}
            </div>
          )}
          {current?.status === "failed" && (
            <p className={styles.problems} role="alert">
              {String(current.validation_report?.error ?? "We couldn't read this file.")} Try
              another file.
            </p>
          )}
          {ready && current.profile && (
            <p className={styles.muted}>
              {current.profile.file_type.toUpperCase()}
              {current.profile.delimiter && (
                <>
                  {" "}
                  · delimiter “
                  {current.profile.delimiter === "\t" ? "tab" : current.profile.delimiter}”
                </>
              )}
              {current.profile.encoding && <> · {current.profile.encoding}</>} ·{" "}
              {current.profile.columns.length} columns
            </p>
          )}
        </div>
      </Card>

      {canEdit && (
        <Card
          title="No ticket history yet?"
          description="Start from an industry template instead. You can change everything later."
          actions={
            !showTemplates && (
              <Button variant="secondary" onClick={() => setShowTemplates(true)}>
                Skip: I&apos;m a startup
              </Button>
            )
          }
        >
          {showTemplates && <TemplatePicker />}
        </Card>
      )}

      <div className={styles.footer}>
        <span />
        {canEdit && (
          <Button
            disabled={!ready}
            loading={advance.isPending}
            onClick={() => advance.mutate({ complete_step: "upload" })}
          >
            Continue to mapping
          </Button>
        )}
      </div>
    </div>
  );
}

function TemplatePicker() {
  const toast = useToast();
  const queryClient = useQueryClient();
  const [choice, setChoice] = useState<string>("");
  const templates = useQuery({
    queryKey: ["onboarding", "templates"],
    queryFn: async () => unwrap(await api.GET("/api/v1/starter-templates")).items,
  });
  const apply = useMutation({
    mutationFn: async (key: string) =>
      unwrap(
        await api.POST("/api/v1/starter-templates/{key}/apply", { params: { path: { key } } }),
      ),
    onSuccess: (result) => {
      queryClient.setQueryData(stateKey, result.state);
      void queryClient.invalidateQueries({ queryKey: ["onboarding", "departments"] });
      toast.push({
        title: `Template applied: ${result.departments_created} departments added`,
        tone: "good",
      });
    },
    onError: (error) =>
      toast.push({
        title: "Couldn't apply template",
        description: errorMessage(error),
        tone: "crit",
      }),
  });

  if (templates.isPending) return <p role="status">Loading templates…</p>;
  if (templates.isError) return <p role="alert">{errorMessage(templates.error)}</p>;
  return (
    <form
      className={styles.stepBody}
      onSubmit={(e) => {
        e.preventDefault();
        if (choice) apply.mutate(choice);
      }}
    >
      <fieldset className={styles.templates}>
        <legend className="apuris-visually-hidden">Industry template</legend>
        {templates.data.map((t) => (
          <label key={t.key} className={styles.template}>
            <span className={styles.templateHead}>
              <input
                type="radio"
                name="template"
                value={t.key}
                checked={choice === t.key}
                onChange={() => setChoice(t.key)}
              />
              {t.name}
            </span>
            <span className={styles.small}>{t.description}</span>
            <span className={styles.muted + " " + styles.small}>
              {t.departments.map((d) => d.name).join(" · ")}
            </span>
          </label>
        ))}
      </fieldset>
      <div>
        <Button type="submit" disabled={!choice} loading={apply.isPending}>
          Use this template
        </Button>
      </div>
    </form>
  );
}
