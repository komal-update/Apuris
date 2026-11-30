import { unwrap } from "@apuris/api-client";
import { Button, Card, Select, useToast } from "@apuris/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api } from "../../api";
import { errorMessage } from "../../lib/forms";
import { TARGET_LABELS, useStateChange, type MappingTarget, type Upload } from "./data";
import styles from "./Onboarding.module.css";
import { problemsWith } from "./validation";

const OPTIONS = (Object.keys(TARGET_LABELS) as MappingTarget[]).map((value) => ({
  value,
  label: TARGET_LABELS[value],
}));

export function MapStep({ upload, canEdit }: { upload: Upload; canEdit: boolean }) {
  const toast = useToast();
  const queryClient = useQueryClient();
  const advance = useStateChange();
  const columns = upload.profile?.columns ?? [];
  const [mapping, setMapping] = useState<Record<string, MappingTarget>>(() => ({
    ...Object.fromEntries(columns.map((c) => [c.name, "ignore" as MappingTarget])),
    ...(upload.profile?.suggested_mapping ?? {}),
    ...(upload.column_mapping ?? {}),
  }));
  const problems = problemsWith(mapping);

  const save = useMutation({
    mutationFn: async () => {
      unwrap(
        await api.POST("/api/v1/onboarding/uploads/{upload_id}/mapping", {
          params: { path: { upload_id: upload.id } },
          body: { mapping },
        }),
      );
      await advance.mutateAsync({ complete_step: "map" });
    },
    onSuccess: () =>
      void queryClient.invalidateQueries({ queryKey: ["onboarding", "upload", upload.id] }),
    onError: (error) =>
      toast.push({
        title: "Couldn't save the mapping",
        description: errorMessage(error),
        tone: "crit",
      }),
  });

  return (
    <div className={styles.stepBody}>
      <Card
        title="Map your columns"
        description="Tell us what each column in your file contains. We've guessed from the headers; Ticket text and Created time are required."
      >
        <div className={styles.mapping}>
          {columns.map((column) => (
            <div key={column.name} className={styles.mapRow}>
              <code>{column.name}</code>
              <div className={styles.examples} aria-label={`Examples from ${column.name}`}>
                {column.examples.length ? (
                  column.examples.map((e) => (
                    <code key={e} title={e}>
                      {e}
                    </code>
                  ))
                ) : (
                  <span>(empty)</span>
                )}
              </div>
              <Select
                label={`Field for column ${column.name}`}
                hideLabel
                options={OPTIONS}
                value={mapping[column.name] ?? "ignore"}
                disabled={!canEdit}
                onChange={(e) =>
                  setMapping({ ...mapping, [column.name]: e.target.value as MappingTarget })
                }
              />
            </div>
          ))}
        </div>
      </Card>
      {problems.length > 0 && (
        <ul className={styles.problems} role="status">
          {problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}
      <div className={styles.footer}>
        <Button variant="ghost" onClick={() => advance.mutate({ current_step: "upload" })}>
          Back
        </Button>
        {canEdit && (
          <Button
            disabled={problems.length > 0}
            loading={save.isPending}
            onClick={() => save.mutate()}
          >
            Save mapping and continue
          </Button>
        )}
      </div>
    </div>
  );
}
