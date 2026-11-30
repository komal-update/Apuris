import { unwrap, type Schemas } from "@apuris/api-client";
import { Button, Card, Checkbox, Input, useToast } from "@apuris/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api } from "../api";
import { useCan } from "../auth/useAuth";
import styles from "./Page.module.css";

type RoutingSettings = Schemas["RoutingSettingsOut"];

export function RoutingPage() {
  const allowed = useCan("onboarding:write");
  const toast = useToast();
  const queryClient = useQueryClient();
  const settings = useQuery({
    queryKey: ["routing-settings"],
    queryFn: async () => unwrap(await api.GET("/api/v1/routing/settings")),
    refetchInterval: (query) =>
      ["queued", "running"].includes(query.state.data?.latest_job?.status ?? "") ? 2500 : false,
  });
  const [threshold, setThreshold] = useState("0.60");
  const confidenceThreshold = settings.data?.confidence_threshold;
  useEffect(() => {
    if (confidenceThreshold !== undefined) setThreshold(confidenceThreshold.toFixed(2));
  }, [confidenceThreshold]);
  const save = useMutation({
    mutationFn: async (body: Schemas["RoutingSettingsUpdate"]) =>
      unwrap(await api.PATCH("/api/v1/routing/settings", { body })),
    onSuccess: (data) => {
      queryClient.setQueryData(["routing-settings"], data);
      toast.push({ title: "Routing settings saved", tone: "good" });
    },
  });
  const retrain = useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/v1/routing/retrain")),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["routing-settings"] }),
  });
  if (!allowed) return <p role="alert">Only workspace owners and admins can manage routing.</p>;
  if (settings.isPending) return <p role="status">Loading routing settings…</p>;
  if (settings.isError) return <p role="alert">We couldn't load routing settings.</p>;
  const data: RoutingSettings = settings.data;
  const metrics = data.department.metrics ?? {};
  const running = ["queued", "running"].includes(data.latest_job?.status ?? "");
  const macroF1 = metrics.macro_f1;
  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div>
          <h1>Routing</h1>
          <p>Choose how Apuris predicts the team and priority for new tickets.</p>
        </div>
      </header>
      <Card
        title="Live department model"
        description="A confidence below the threshold sends the ticket to Triage."
      >
        <dl className={styles.facts}>
          <div>
            <dt>Strategy</dt>
            <dd>{data.department.strategy}</dd>
          </div>
          <div>
            <dt>Version</dt>
            <dd>{data.department.version ?? "Built-in zero-shot"}</dd>
          </div>
          <div>
            <dt>Validation macro F1</dt>
            <dd>{typeof macroF1 === "number" ? macroF1.toFixed(3) : "Not evaluated yet"}</dd>
          </div>
          <div>
            <dt>Priority strategy</dt>
            <dd>{data.priority.strategy}</dd>
          </div>
          <div>
            <dt>Trained</dt>
            <dd>
              {data.department.trained_at
                ? new Date(data.department.trained_at).toLocaleString()
                : "No trained artifact"}
            </dd>
          </div>
        </dl>
        {Boolean(metrics.per_class_recall) && (
          <details>
            <summary>Validation metrics</summary>
            <pre>{JSON.stringify(metrics, null, 2)}</pre>
          </details>
        )}
      </Card>
      <Card title="Routing controls">
        <form
          className={styles.form}
          onSubmit={(event) => {
            event.preventDefault();
            save.mutate({ confidence_threshold: Number(threshold) });
          }}
        >
          <Checkbox
            label="Use the ML classifier for new tickets"
            checked={data.classifier_enabled}
            onChange={(event) => save.mutate({ classifier_enabled: event.target.checked })}
          />
          <Input
            label="Confidence threshold"
            type="number"
            min="0"
            max="1"
            step="0.01"
            value={threshold}
            onChange={(event) => setThreshold(event.target.value)}
            hint="Default: 0.60. Lower-confidence predictions go to Triage."
          />
          <Button type="submit" loading={save.isPending}>
            Save threshold
          </Button>
        </form>
      </Card>
      <Card
        title="Retrain from confirmed history"
        description="Closed tickets routed by an agent are combined with labelled onboarding history."
      >
        {data.latest_job && (
          <p role="status">
            {data.latest_job.status === "running" || data.latest_job.status === "queued"
              ? `Training: ${data.latest_job.stage ?? data.latest_job.status} · ${Math.round(data.latest_job.progress)}%`
              : data.latest_job.status === "failed"
                ? data.latest_job.error
                : `Last training completed ${new Date(data.latest_job.finished_at ?? data.latest_job.created_at).toLocaleString()}`}
          </p>
        )}
        {retrain.isError && <p role="alert">We couldn't start routing training. Try again.</p>}
        <Button
          variant="secondary"
          loading={running || retrain.isPending}
          onClick={() => retrain.mutate()}
        >
          Retrain routing
        </Button>
      </Card>
    </div>
  );
}
