import { unwrap, type Schemas } from "@apuris/api-client";
import { Button, Card, Input, Select, Textarea, useToast } from "@apuris/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api } from "../api";
import { useCan } from "../auth/useAuth";
import styles from "./Page.module.css";
import { useDepartments } from "./tickets/data";

type Hours = Schemas["BusinessHoursOut"];
type Rule = Schemas["RuleOut"];

export function SlaSettingsPage() {
  const canWrite = useCan("onboarding:write");
  const toast = useToast();
  const client = useQueryClient();
  const departments = useDepartments();
  const [departmentId, setDepartmentId] = useState("");
  const hours = useQuery({
    queryKey: ["business-hours", departmentId],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/business-hours", {
          params: { query: { department_id: departmentId || undefined } },
        }),
      ),
  });
  const rules = useQuery({
    queryKey: ["sla-rules"],
    queryFn: async () => unwrap(await api.GET("/api/v1/sla/escalation-rules")),
  });
  const escalations = useQuery({
    queryKey: ["sla-escalations"],
    queryFn: async () => unwrap(await api.GET("/api/v1/sla/escalations")),
  });
  const [schedule, setSchedule] = useState("");
  const [holidays, setHolidays] = useState("");
  const [timezone, setTimezone] = useState("Asia/Kolkata");
  const [medium, setMedium] = useState("0.4");
  const [high, setHigh] = useState("0.7");
  const [ruleName, setRuleName] = useState("High risk to lead");
  useEffect(() => {
    if (!hours.data) return;
    setSchedule(JSON.stringify(hours.data.weekly_schedule, null, 2));
    setHolidays(JSON.stringify(hours.data.holidays ?? [], null, 2));
    setTimezone(hours.data.timezone);
    setMedium(String(hours.data.risk_thresholds?.medium ?? 0.4));
    setHigh(String(hours.data.risk_thresholds?.high ?? 0.7));
  }, [hours.data]);
  const saveHours = useMutation({
    mutationFn: async () => {
      const body: Schemas["BusinessHoursIn"] = {
        timezone,
        weekly_schedule: JSON.parse(schedule) as Hours["weekly_schedule"],
        holidays: JSON.parse(holidays) as Hours["holidays"],
        risk_thresholds: { medium: Number(medium), high: Number(high) },
      };
      return unwrap(
        await api.PUT("/api/v1/business-hours", {
          body,
          params: { query: { department_id: departmentId || undefined } },
        }),
      );
    },
    onSuccess: (value) => {
      client.setQueryData(["business-hours", departmentId], value);
      toast.push({ title: "SLA settings saved", tone: "good" });
    },
  });
  const addRule = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/api/v1/sla/escalation-rules", {
          body: {
            name: ruleName,
            condition: { risk_band: "high" },
            actions: [{ type: "notify_lead" }, { type: "raise_priority" }],
            is_active: true,
          },
        }),
      ),
    onSuccess: () => {
      setRuleName("");
      void client.invalidateQueries({ queryKey: ["sla-rules"] });
      toast.push({ title: "Escalation rule created", tone: "good" });
    },
  });
  if (hours.isPending || rules.isPending) return <p role="status">Loading SLA settings…</p>;
  if (hours.isError || rules.isError) return <p role="alert">We couldn’t load SLA settings.</p>;
  const currentRules: Rule[] = rules.data;
  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div>
          <h1>SLA settings</h1>
          <p>Set working time, risk bands, and escalation rules for this workspace.</p>
        </div>
      </header>
      <Card title="Business hours and risk thresholds">
        <Select
          label="Schedule scope"
          options={[
            { value: "", label: "Workspace default" },
            ...(departments.data ?? []).map((department) => ({
              value: department.id,
              label: department.name,
            })),
          ]}
          value={departmentId}
          onChange={(event) => setDepartmentId(event.target.value)}
        />
        <form
          className={styles.form}
          onSubmit={(event) => {
            event.preventDefault();
            saveHours.mutate();
          }}
        >
          <Input
            label="Timezone"
            value={timezone}
            onChange={(event) => setTimezone(event.target.value)}
          />
          <Textarea
            label="Weekly schedule (JSON)"
            value={schedule}
            onChange={(event) => setSchedule(event.target.value)}
            rows={8}
          />
          <Textarea
            label="Holiday dates (JSON)"
            value={holidays}
            onChange={(event) => setHolidays(event.target.value)}
            rows={5}
          />
          <div className={styles.grid2}>
            <Input
              label="Medium risk threshold"
              type="number"
              min="0"
              max="1"
              step="0.01"
              value={medium}
              onChange={(event) => setMedium(event.target.value)}
            />
            <Input
              label="High risk threshold"
              type="number"
              min="0"
              max="1"
              step="0.01"
              value={high}
              onChange={(event) => setHigh(event.target.value)}
            />
          </div>
          <Button type="submit" loading={saveHours.isPending} disabled={!canWrite}>
            Save SLA settings
          </Button>
          {saveHours.isError && (
            <p role="alert">Check the schedule, holidays, and threshold values.</p>
          )}
        </form>
      </Card>
      <Card
        title="Escalation rules"
        description="A rule fires once per ticket and rule level. Existing tickets are checked every minute."
      >
        <form
          className={styles.inline}
          onSubmit={(event) => {
            event.preventDefault();
            addRule.mutate();
          }}
        >
          <Input
            label="Rule name"
            value={ruleName}
            onChange={(event) => setRuleName(event.target.value)}
          />
          <Button
            type="submit"
            loading={addRule.isPending}
            disabled={!canWrite || !ruleName.trim()}
          >
            Add high risk rule
          </Button>
        </form>
        <ul>
          {currentRules.map((rule) => (
            <li key={rule.id}>
              {rule.name} · {JSON.stringify(rule.condition)} →{" "}
              {rule.actions.map((action) => String(action.type)).join(", ")}
            </li>
          ))}
        </ul>
        {addRule.isError && <p role="alert">We couldn’t save that escalation rule.</p>}
      </Card>
      <Card title="Recent escalations">
        {escalations.isPending ? (
          <p role="status">Loading escalations…</p>
        ) : (
          <ul>
            {(escalations.data ?? []).map((item) => (
              <li key={item.id}>
                {new Date(String(item.at)).toLocaleString()} ·{" "}
                <a href={`/tickets/${item.ticket_id}`}>{item.ticket_id}</a> · level {item.level}
              </li>
            ))}
          </ul>
        )}
        {!escalations.isPending && !escalations.data?.length && <p>No escalations yet.</p>}
      </Card>
    </div>
  );
}
