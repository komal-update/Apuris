import { unwrap, type Schemas } from "@apuris/api-client";
import { Button, Card, useToast } from "@apuris/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../api";
import { useCan } from "../auth/useAuth";
import { useDepartments } from "./tickets/data";
import styles from "./AnalyticsAlertsPage.module.css";

type Rule = Schemas["AlertRuleOut"];
type KpiDefinition = Schemas["KpiDefinitionOut"];

const DEFAULT_KPI = "first_reply_sla_met";

function localTime(at: string, timezone: string) {
  return new Intl.DateTimeFormat("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: timezone,
  }).format(new Date(at));
}

export function AnalyticsAlertsPage() {
  const canManage = useCan("onboarding:write");
  const toast = useToast();
  const client = useQueryClient();
  const departments = useDepartments();
  const [editing, setEditing] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [kpi, setKpi] = useState(DEFAULT_KPI);
  const [operator, setOperator] = useState<"below" | "above">("below");
  const [threshold, setThreshold] = useState("90");
  const [days, setDays] = useState("1");
  const [departmentId, setDepartmentId] = useState("");
  const [priority, setPriority] = useState("");
  const [email, setEmail] = useState("");
  const [webhook, setWebhook] = useState("");
  const [emailEnabled, setEmailEnabled] = useState(true);
  const [slackEnabled, setSlackEnabled] = useState(false);
  const definitions = useQuery({
    queryKey: ["analytics", "definitions"],
    queryFn: async () => unwrap(await api.GET("/api/v1/analytics/definitions")),
  });
  const rules = useQuery({
    queryKey: ["analytics", "alert-rules"],
    queryFn: async () => unwrap(await api.GET("/api/v1/analytics/alert-rules")),
  });
  const alerts = useQuery({
    queryKey: ["analytics", "alerts"],
    queryFn: async () => unwrap(await api.GET("/api/v1/analytics/alerts")),
  });
  const hours = useQuery({
    queryKey: ["business-hours", departmentId],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/business-hours", {
          params: { query: { department_id: departmentId || undefined } },
        }),
      ),
  });
  const ruleMutation = useMutation({
    mutationFn: async () => {
      const channels: Array<"email" | "slack"> = [];
      if (emailEnabled) channels.push("email");
      if (slackEnabled) channels.push("slack");
      const body: Schemas["AlertRuleIn"] = {
        name: name.trim(),
        kpi_code: kpi,
        condition: { operator, value: Number(threshold), days: Number(days) },
        scope: {
          ...(departmentId ? { department_id: departmentId } : {}),
          ...(priority ? { priority } : {}),
        },
        channels,
        recipients: [email.trim(), webhook.trim()].filter(Boolean),
        is_active: true,
      };
      if (editing) {
        return unwrap(
          await api.PUT("/api/v1/analytics/alert-rules/{rule_id}", {
            params: { path: { rule_id: editing } },
            body,
          }),
        );
      }
      return unwrap(await api.POST("/api/v1/analytics/alert-rules", { body }));
    },
    onSuccess: () => {
      clearForm();
      void client.invalidateQueries({ queryKey: ["analytics", "alert-rules"] });
      toast.push({ title: editing ? "Alert rule updated" : "Alert rule created", tone: "good" });
    },
  });
  const deleteMutation = useMutation({
    mutationFn: async (id: string) =>
      unwrap(
        await api.DELETE("/api/v1/analytics/alert-rules/{rule_id}", {
          params: { path: { rule_id: id } },
        }),
      ),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["analytics", "alert-rules"] });
      void client.invalidateQueries({ queryKey: ["analytics", "alerts"] });
      toast.push({ title: "Alert rule deleted", tone: "good" });
    },
  });
  const evaluate = useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/v1/analytics/alerts/evaluate")),
    onSuccess: () => {
      toast.push({ title: "Alert evaluation scheduled", tone: "good" });
      void client.invalidateQueries({ queryKey: ["analytics", "alerts"] });
    },
  });

  function clearForm() {
    setEditing(null);
    setName("");
    setKpi(DEFAULT_KPI);
    setOperator("below");
    setThreshold("90");
    setDays("1");
    setDepartmentId("");
    setPriority("");
    setEmail("");
    setWebhook("");
    setEmailEnabled(true);
    setSlackEnabled(false);
  }

  function edit(rule: Rule) {
    setEditing(rule.id);
    setName(rule.name);
    setKpi(rule.kpi_code);
    setOperator((rule.condition.operator as "below" | "above") ?? "below");
    setThreshold(String(rule.condition.value ?? 90));
    setDays(String(rule.condition.days ?? 1));
    setDepartmentId(String(rule.scope?.department_id ?? ""));
    setPriority(String(rule.scope?.priority ?? ""));
    setEmailEnabled((rule.channels ?? []).includes("email"));
    setSlackEnabled((rule.channels ?? []).includes("slack"));
    setEmail((rule.recipients ?? []).find((value) => value.includes("@")) ?? "");
    setWebhook((rule.recipients ?? []).find((value) => value.startsWith("https://")) ?? "");
  }

  const kpis: KpiDefinition[] = definitions.data ?? [];
  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div>
          <h1>Analytics alerts</h1>
          <p>Notify your team when a KPI moves outside its target.</p>
        </div>
        <Link to="/">Back to dashboard</Link>
      </header>

      {canManage && (
        <Card title={editing ? "Edit alert rule" : "Create alert rule"}>
          <form
            className={styles.form}
            onSubmit={(event) => {
              event.preventDefault();
              ruleMutation.mutate();
            }}
          >
            <label>
              Rule name
              <input
                value={name}
                onChange={(event) => setName(event.target.value)}
                required
                minLength={2}
                maxLength={120}
              />
            </label>
            <label>
              KPI
              <select value={kpi} onChange={(event) => setKpi(event.target.value)}>
                {kpis.map((item) => (
                  <option key={item.code} value={item.code}>
                    {item.name}
                  </option>
                ))}
              </select>
            </label>
            <div className={styles.condition}>
              <label>
                Condition
                <select
                  value={operator}
                  onChange={(event) => setOperator(event.target.value as "below" | "above")}
                >
                  <option value="below">Falls below</option>
                  <option value="above">Rises above</option>
                </select>
              </label>
              <label>
                Threshold
                <input
                  type="number"
                  value={threshold}
                  onChange={(event) => setThreshold(event.target.value)}
                  required
                />
              </label>
              <label>
                Over days
                <input
                  type="number"
                  min={1}
                  max={90}
                  value={days}
                  onChange={(event) => setDays(event.target.value)}
                  required
                />
              </label>
            </div>
            <div className={styles.condition}>
              <label>
                Department scope
                <select
                  value={departmentId}
                  onChange={(event) => setDepartmentId(event.target.value)}
                >
                  <option value="">All departments</option>
                  {(departments.data ?? []).map((department) => (
                    <option key={department.id} value={department.id}>
                      {department.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Priority scope
                <select value={priority} onChange={(event) => setPriority(event.target.value)}>
                  <option value="">All priorities</option>
                  {["P1", "P2", "P3", "P4"].map((value) => (
                    <option key={value}>{value}</option>
                  ))}
                </select>
              </label>
            </div>
            <fieldset>
              <legend>Delivery channels</legend>
              <label className={styles.check}>
                <input
                  type="checkbox"
                  checked={emailEnabled}
                  onChange={(event) => setEmailEnabled(event.target.checked)}
                />{" "}
                Email
              </label>
              <label className={styles.check}>
                <input
                  type="email"
                  placeholder="alerts@example.com"
                  value={email}
                  onChange={(event) => setEmail(event.target.value)}
                  disabled={!emailEnabled}
                  required={emailEnabled}
                />{" "}
                Email recipient
              </label>
              <label className={styles.check}>
                <input
                  type="checkbox"
                  checked={slackEnabled}
                  onChange={(event) => setSlackEnabled(event.target.checked)}
                />{" "}
                Slack webhook
              </label>
              <label className={styles.check}>
                <input
                  type="url"
                  placeholder="https://hooks.slack.com/services/…"
                  value={webhook}
                  onChange={(event) => setWebhook(event.target.value)}
                  disabled={!slackEnabled}
                  required={slackEnabled}
                />{" "}
                Incoming webhook URL
              </label>
            </fieldset>
            {ruleMutation.isError ? (
              <p role="alert">
                We couldn’t save this rule. Check the KPI, threshold and delivery recipients.
              </p>
            ) : null}
            <div className={styles.actions}>
              <Button
                type="submit"
                disabled={ruleMutation.isPending || (!emailEnabled && !slackEnabled)}
              >
                {ruleMutation.isPending ? "Saving…" : editing ? "Save changes" : "Create rule"}
              </Button>
              {editing && (
                <Button type="button" variant="secondary" onClick={clearForm}>
                  Cancel edit
                </Button>
              )}
            </div>
          </form>
        </Card>
      )}

      <Card title="Alert rules">
        {rules.isPending ? (
          <p role="status">Loading alert rules…</p>
        ) : rules.isError ? (
          <p role="alert">We couldn’t load alert rules.</p>
        ) : rules.data.length ? (
          <div className={styles.list}>
            {rules.data.map((rule) => (
              <article className={styles.rule} key={rule.id}>
                <div>
                  <strong>{rule.name}</strong>
                  <p>
                    {kpis.find((item) => item.code === rule.kpi_code)?.name ?? rule.kpi_code}{" "}
                    {String(rule.condition.operator ?? "below")} {String(rule.condition.value)} for{" "}
                    {String(rule.condition.days ?? 1)} day(s)
                  </p>
                  <span>{(rule.channels ?? []).join(" + ") || "In-app"}</span>
                </div>
                {canManage && (
                  <div className={styles.actions}>
                    <Button size="sm" variant="secondary" onClick={() => edit(rule)}>
                      Edit
                    </Button>
                    <Button
                      size="sm"
                      variant="danger"
                      onClick={() => deleteMutation.mutate(rule.id)}
                      disabled={deleteMutation.isPending}
                    >
                      Delete
                    </Button>
                  </div>
                )}
              </article>
            ))}
          </div>
        ) : (
          <p className={styles.muted}>No alert rules yet.</p>
        )}
      </Card>

      <Card title="Recent alerts">
        <div className={styles.recentHeader}>
          <p className={styles.muted}>Alerts are evaluated hourly after the rollups refresh.</p>
          {canManage && (
            <Button
              variant="secondary"
              onClick={() => evaluate.mutate()}
              disabled={evaluate.isPending}
            >
              Evaluate now
            </Button>
          )}
        </div>
        {alerts.isPending ? (
          <p role="status">Loading recent alerts…</p>
        ) : alerts.isError ? (
          <p role="alert">We couldn’t load recent alerts.</p>
        ) : alerts.data.length ? (
          <div className={styles.list}>
            {alerts.data.map((alert) => (
              <article className={styles.alert} key={alert.id}>
                <div>
                  <strong>{alert.message}</strong>
                  <p>
                    {kpis.find((item) => item.code === alert.kpi_code)?.name ?? alert.kpi_code} ·
                    value {alert.value}
                  </p>
                </div>
                <time dateTime={alert.at}>
                  {localTime(alert.at, hours.data?.timezone ?? "Asia/Kolkata")}
                </time>
              </article>
            ))}
          </div>
        ) : (
          <p className={styles.muted}>
            No alerts have fired. Your recent alert history will appear here.
          </p>
        )}
      </Card>
    </div>
  );
}
