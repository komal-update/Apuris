import { unwrap, type Schemas } from "@apuris/api-client";
import { Button, Card, Checkbox, Input, Select, useToast } from "@apuris/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api } from "../../api";
import { errorMessage } from "../../lib/forms";
import { stateKey, useStateChange } from "./data";
import { PRIORITIES, slaErrors, type Priority, type Row } from "./validation";
import styles from "./Onboarding.module.css";

type Hours = Schemas["BusinessHoursOut"];
const DAYS: { id: string; label: string }[] = [
  { id: "mon", label: "Monday" },
  { id: "tue", label: "Tuesday" },
  { id: "wed", label: "Wednesday" },
  { id: "thu", label: "Thursday" },
  { id: "fri", label: "Friday" },
  { id: "sat", label: "Saturday" },
  { id: "sun", label: "Sunday" },
];
const TIMEZONES = [
  "Asia/Kolkata",
  "UTC",
  "Europe/London",
  "Europe/Lisbon",
  "Europe/Berlin",
  "America/New_York",
  "America/Chicago",
  "America/Los_Angeles",
  "Asia/Singapore",
  "Asia/Tokyo",
  "Australia/Sydney",
];

// The form edits the first opening period of each day; any further periods (set through
// the API) are kept as they are rather than silently dropped on save.
type DayState = { open: boolean; start: string; end: string; extra: Schemas["TimeRange"][] };

export function SlaStep({ canEdit }: { canEdit: boolean }) {
  const policies = useQuery({
    queryKey: ["onboarding", "sla"],
    queryFn: async () => unwrap(await api.GET("/api/v1/sla-policies")).items,
  });
  const hours = useQuery({
    queryKey: ["onboarding", "hours"],
    queryFn: async () => unwrap(await api.GET("/api/v1/business-hours")),
  });
  if (policies.isPending || hours.isPending) return <p role="status">Loading SLA targets…</p>;
  if (policies.isError || hours.isError)
    return <p role="alert">{errorMessage(policies.error ?? hours.error)}</p>;
  return <SlaForm policies={policies.data} hours={hours.data} canEdit={canEdit} />;
}

function SlaForm({
  policies,
  hours,
  canEdit,
}: {
  policies: Schemas["SlaPolicyOut"][];
  hours: Hours;
  canEdit: boolean;
}) {
  const toast = useToast();
  const queryClient = useQueryClient();
  const advance = useStateChange();
  const [rows, setRows] = useState<Record<Priority, Row>>(() => {
    const byPriority = Object.fromEntries(policies.map((p) => [p.priority, p]));
    return Object.fromEntries(
      PRIORITIES.map((p) => [
        p,
        {
          firstHours: String((byPriority[p]?.first_response_mins ?? 60) / 60),
          resolutionHours: String((byPriority[p]?.resolution_mins ?? 480) / 60),
        },
      ]),
    ) as Record<Priority, Row>;
  });
  const [businessOnly, setBusinessOnly] = useState(
    policies.every((p) => p.business_hours_only ?? true),
  );
  // Until the user touches the checkbox, each priority keeps its own setting.
  const [businessOnlyTouched, setBusinessOnlyTouched] = useState(false);
  const originalBusinessOnly = Object.fromEntries(
    policies.map((p) => [p.priority, p.business_hours_only ?? true]),
  ) as Partial<Record<Priority, boolean>>;
  const mixedBusinessOnly = new Set(Object.values(originalBusinessOnly)).size > 1;
  const [timezone, setTimezone] = useState(hours.timezone);
  const [week, setWeek] = useState<Record<string, DayState>>(() =>
    Object.fromEntries(
      DAYS.map(({ id }) => {
        const [range, ...extra] = hours.weekly_schedule[id] ?? [];
        return [
          id,
          {
            open: Boolean(range),
            start: range?.start ?? "09:00",
            end: range?.end ?? "18:00",
            extra,
          },
        ];
      }),
    ),
  );
  const errors = slaErrors(rows);
  const weekError = Object.entries(week).find(([, d]) => d.open && d.end <= d.start);

  const save = useMutation({
    mutationFn: async () => {
      unwrap(
        await api.PUT("/api/v1/sla-policies", {
          body: {
            items: PRIORITIES.map((priority) => ({
              priority,
              first_response_mins: Math.round(Number(rows[priority].firstHours) * 60),
              resolution_mins: Math.round(Number(rows[priority].resolutionHours) * 60),
              business_hours_only: businessOnlyTouched
                ? businessOnly
                : (originalBusinessOnly[priority] ?? businessOnly),
            })),
          },
        }),
      );
      unwrap(
        await api.PUT("/api/v1/business-hours", {
          body: {
            timezone,
            holidays: hours.holidays ?? [],
            weekly_schedule: Object.fromEntries(
              Object.entries(week).map(([day, d]) => [
                day,
                d.open ? [{ start: d.start, end: d.end }, ...d.extra] : [],
              ]),
            ),
          },
        }),
      );
      return advance.mutateAsync({ complete_step: "sla" });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["onboarding"] });
      void queryClient.invalidateQueries({ queryKey: stateKey });
    },
    onError: (error) =>
      toast.push({
        title: "Couldn't save SLA targets",
        description: errorMessage(error),
        tone: "crit",
      }),
  });

  const setRow = (p: Priority, patch: Partial<Row>) =>
    setRows({ ...rows, [p]: { ...rows[p], ...patch } });
  const timezones = TIMEZONES.includes(timezone) ? TIMEZONES : [timezone, ...TIMEZONES];

  return (
    <form
      className={styles.stepBody}
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
      noValidate
    >
      <Card
        title="SLA targets"
        description="How quickly your team should reply to and resolve tickets of each priority."
      >
        <table className={styles.slaTable}>
          <caption className="apuris-visually-hidden">SLA targets by priority</caption>
          <thead>
            <tr>
              <th scope="col">Priority</th>
              <th scope="col">First reply (hours)</th>
              <th scope="col">Resolution (hours)</th>
            </tr>
          </thead>
          <tbody>
            {PRIORITIES.map((p) => (
              <tr key={p}>
                <th scope="row">{p}</th>
                <td>
                  <Input
                    label={`${p} first reply in hours`}
                    hideLabel
                    type="number"
                    min={0.25}
                    step={0.25}
                    value={rows[p].firstHours}
                    disabled={!canEdit}
                    onChange={(e) => setRow(p, { firstHours: e.target.value })}
                    error={errors[p]}
                  />
                </td>
                <td>
                  <Input
                    label={`${p} resolution in hours`}
                    hideLabel
                    type="number"
                    min={0.5}
                    step={0.5}
                    value={rows[p].resolutionHours}
                    disabled={!canEdit}
                    onChange={(e) => setRow(p, { resolutionHours: e.target.value })}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <Checkbox
          label="Count only business hours"
          hint={
            mixedBusinessOnly && !businessOnlyTouched
              ? "Your priorities currently differ; they keep their own settings unless you change this."
              : "Timers pause outside the opening hours below."
          }
          checked={businessOnly}
          disabled={!canEdit}
          onChange={(e) => {
            setBusinessOnly(e.target.checked);
            setBusinessOnlyTouched(true);
          }}
        />
      </Card>

      <Card title="Business hours">
        <div className={styles.stepBody}>
          <Select
            label="Time zone"
            options={timezones.map((z) => ({ value: z, label: z }))}
            value={timezone}
            disabled={!canEdit}
            onChange={(e) => setTimezone(e.target.value)}
          />
          <fieldset className={styles.week} disabled={!canEdit}>
            <legend className={styles.small}>Weekly schedule</legend>
            {DAYS.map(({ id, label }) => {
              const day = week[id]!;
              const update = (patch: Partial<DayState>) =>
                setWeek({ ...week, [id]: { ...day, ...patch } });
              return (
                <div key={id} className={styles.day}>
                  <Checkbox
                    label={label}
                    checked={day.open}
                    onChange={(e) => update({ open: e.target.checked })}
                  />
                  <Input
                    label={`${label} opens`}
                    hideLabel
                    type="time"
                    value={day.start}
                    disabled={!day.open || !canEdit}
                    onChange={(e) => update({ start: e.target.value })}
                  />
                  <Input
                    label={`${label} closes`}
                    hideLabel
                    type="time"
                    value={day.end}
                    disabled={!day.open || !canEdit}
                    onChange={(e) => update({ end: e.target.value })}
                  />
                  {day.open && day.extra.length > 0 && (
                    <span className={styles.small + " " + styles.muted}>
                      + {day.extra.map((r) => `${r.start}–${r.end}`).join(", ")} (kept)
                    </span>
                  )}
                </div>
              );
            })}
          </fieldset>
          {weekError && (
            <p className={styles.problems} role="alert">
              Closing time must be after opening time.
            </p>
          )}
        </div>
      </Card>

      <div className={styles.footer}>
        <Button variant="ghost" onClick={() => advance.mutate({ current_step: "departments" })}>
          Back
        </Button>
        {canEdit && (
          <Button
            type="submit"
            disabled={Object.keys(errors).length > 0 || Boolean(weekError)}
            loading={save.isPending}
          >
            Save and finish setup
          </Button>
        )}
      </div>
    </form>
  );
}
