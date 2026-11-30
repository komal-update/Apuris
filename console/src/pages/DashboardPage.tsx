import { BarChart, HeatmapChart, LineChart, PieChart } from "echarts/charts";
import {
  AriaComponent,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TooltipComponent,
  VisualMapComponent,
} from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import ReactEChartsCore from "echarts-for-react/lib/core";
import type { EChartsCoreOption as EChartsOption } from "echarts/core";
import { unwrap, type Schemas } from "@apuris/api-client";
import { Card, EmptyState } from "@apuris/ui";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { api } from "../api";
import { useMe } from "../auth/useAuth";
import { useVersion, useVersions } from "./tree/data";
import { useDepartments } from "./tickets/data";
import styles from "./DashboardPage.module.css";

echarts.use([
  AriaComponent,
  BarChart,
  CanvasRenderer,
  GridComponent,
  HeatmapChart,
  LegendComponent,
  LineChart,
  MarkLineComponent,
  PieChart,
  TooltipComponent,
  VisualMapComponent,
]);

type Kpi = Schemas["KpiValue"];
type Point = Schemas["SeriesPoint"];
type BreakdownItem = Schemas["BreakdownItem"];
type AnalyticsQuery = {
  from: string;
  to: string;
  grain: "day";
  department_id?: string;
  priority?: string;
  channel?: string;
  category_id?: string;
};
type ChartRow = { label: string; value: number | null; key?: string | null };
type DrillFilters = {
  department_id?: string;
  priority?: string;
  channel?: string;
  category_id?: string;
  closure_code_id?: string;
  weekday?: number;
  hour?: number;
};

const KPI_TILES = [
  "tickets_created",
  "first_reply_sla_met",
  "sla_breaches",
  "first_reply_median",
  "resolution_median",
  "csat_average",
  "chat_deflection_rate",
  "ai_routing_accuracy",
];

const PALETTE = ["#257d77", "#5574c9", "#e28a46", "#bd5b62", "#8564ad", "#42a17a", "#bb9b3e"];

function compact(value: number | null | undefined) {
  if (value == null || !Number.isFinite(value)) return "—";
  return new Intl.NumberFormat("en-IN", { notation: "compact", maximumFractionDigits: 1 }).format(
    value,
  );
}

function displayValue(kpi: Kpi) {
  if (kpi.value == null) return "—";
  if (kpi.unit === "percent") return `${kpi.value.toFixed(1)}%`;
  if (kpi.unit === "business minutes") {
    const mins = Math.round(kpi.value);
    if (mins < 60) return `${mins} min`;
    const hours = mins / 60;
    return `${hours.toFixed(hours < 10 ? 1 : 0)} h`;
  }
  return kpi.unit === "score" ? kpi.value.toFixed(2) : compact(kpi.value);
}

function zonedDate(value: Date, timezone: string) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    timeZone: timezone,
  }).formatToParts(value);
  const fields = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return `${fields.year}-${fields.month}-${fields.day}`;
}

function dateValue(value: string, timezone: string, endExclusive = false) {
  const date = new Date(value);
  if (endExclusive) date.setTime(date.getTime() - 1);
  return zonedDate(date, timezone);
}

function localDay(value: string, timezone: string) {
  return new Intl.DateTimeFormat("en-IN", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: timezone,
  }).format(new Date(value));
}

function localMidnight(date: string, timezone: string) {
  const [year, month, day] = date.split("-").map(Number);
  const desired = Date.UTC(year ?? 1970, (month ?? 1) - 1, day ?? 1);
  let candidate = desired;
  for (let attempt = 0; attempt < 3; attempt += 1) {
    const parts = new Intl.DateTimeFormat("en-GB", {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hourCycle: "h23",
      timeZone: timezone,
    }).formatToParts(new Date(candidate));
    const fields = Object.fromEntries(parts.map((part) => [part.type, Number(part.value)]));
    const shownAsUtc = Date.UTC(
      fields.year ?? 1970,
      (fields.month ?? 1) - 1,
      fields.day ?? 1,
      fields.hour ?? 0,
      fields.minute ?? 0,
      fields.second ?? 0,
    );
    candidate += desired - shownAsUtc;
  }
  return new Date(candidate).toISOString();
}

function addCalendarDays(date: string, amount: number) {
  const [year, month, day] = date.split("-").map(Number);
  const shifted = new Date(Date.UTC(year ?? 1970, (month ?? 1) - 1, (day ?? 1) + amount));
  return shifted.toISOString().slice(0, 10);
}

function defaultRange(preset: string, timezone: string) {
  const today = zonedDate(new Date(), timezone);
  const [year, month] = today.split("-").map(Number);
  const dayCount = Number(preset);
  let fromDate = addCalendarDays(today, -(Number.isFinite(dayCount) ? dayCount : 30) + 1);
  if (preset === "quarter") {
    fromDate = `${year}-${String(Math.floor(((month ?? 1) - 1) / 3) * 3 + 1).padStart(2, "0")}-01`;
  } else if (preset === "ytd") {
    fromDate = `${year}-01-01`;
  }
  const throughDate = addCalendarDays(today, 1);
  return { from: localMidnight(fromDate, timezone), to: localMidnight(throughDate, timezone) };
}

function token(name: string, fallback: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;
}

function useChartTheme() {
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const observer = new MutationObserver(() => setRevision((value) => value + 1));
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-theme"],
    });
    const changed = () => setRevision((value) => value + 1);
    const media =
      typeof window.matchMedia === "function"
        ? window.matchMedia("(prefers-color-scheme: dark)")
        : null;
    media?.addEventListener("change", changed);
    return () => {
      observer.disconnect();
      media?.removeEventListener("change", changed);
    };
  }, []);
  return useMemo(
    () => ({
      text: token("--color-text", "#172323"),
      muted: token("--color-text-muted", "#526060"),
      border: token("--color-border", "#d5dcdc"),
      surface: token("--color-surface", "#fff"),
      accent: token("--color-accent", PALETTE[0] ?? "#257d77"),
      good: token("--color-good", "#287a5b"),
      warn: token("--color-warn", "#a25b1b"),
    }),
    // Theme changes increment this value and rebuild each chart option.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [revision],
  );
}

function downloadCsv(name: string, rows: ChartRow[]) {
  const escape = (value: string | number | null | undefined) =>
    `"${String(value ?? "").replaceAll('"', '""')}"`;
  const content = [
    "label,value",
    ...rows.map((row) => `${escape(row.label)},${escape(row.value)}`),
  ].join("\n");
  const url = URL.createObjectURL(new Blob([content], { type: "text/csv;charset=utf-8" }));
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `${name.toLowerCase().replaceAll(/[^a-z0-9]+/g, "-")}.csv`;
  anchor.click();
  URL.revokeObjectURL(url);
}

function tableRows(rows: ChartRow[]) {
  return (
    <details className={styles.dataDetails}>
      <summary>View chart data</summary>
      <div className={styles.tableWrap}>
        <table>
          <caption className={styles.srOnly}>Chart data table</caption>
          <thead>
            <tr>
              <th scope="col">Category</th>
              <th scope="col">Value</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              <tr key={`${row.label}-${index}`}>
                <th scope="row">{row.label}</th>
                <td>{row.value ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

function ChartPanel({
  title,
  summary,
  option,
  rows,
  onSelect,
  onExport,
  onReset,
}: {
  title: string;
  summary: string;
  option: EChartsOption;
  rows: ChartRow[];
  onSelect?: (index: number) => void;
  onExport?: () => void;
  onReset?: () => void;
}) {
  const events = onSelect
    ? { click: (event: { dataIndex?: number }) => onSelect(event.dataIndex ?? 0) }
    : undefined;
  return (
    <Card>
      <section className={styles.chartPanel} aria-label={title}>
        <div className={styles.chartHeader}>
          <div>
            <h2>{title}</h2>
            <p>{summary}</p>
          </div>
          <div className={styles.chartActions}>
            {onReset && (
              <button className={styles.exportButton} type="button" onClick={onReset}>
                Reset tree
              </button>
            )}
            <button className={styles.exportButton} type="button" onClick={onExport}>
              Export CSV
            </button>
          </div>
        </div>
        {rows.length ? (
          <>
            <p className={styles.srOnly} role="note">
              {summary}
            </p>
            <ReactEChartsCore
              echarts={echarts}
              option={option}
              onEvents={events}
              notMerge
              lazyUpdate
              style={{ height: 270, width: "100%" }}
            />
            {tableRows(rows)}
          </>
        ) : (
          <EmptyState
            icon="▥"
            title="No data in this range"
            description="Data appears after your first tickets."
          />
        )}
      </section>
    </Card>
  );
}

function barOption(
  rows: ChartRow[],
  theme: ReturnType<typeof useChartTheme>,
  horizontal = false,
): EChartsOption {
  return {
    animationDuration: 250,
    color: PALETTE,
    aria: { enabled: true },
    grid: { left: horizontal ? 110 : 42, right: 20, top: 20, bottom: 36, containLabel: true },
    tooltip: {
      trigger: "axis",
      backgroundColor: theme.surface,
      borderColor: theme.border,
      textStyle: { color: theme.text },
    },
    xAxis: horizontal
      ? {
          type: "value",
          axisLabel: { color: theme.muted },
          splitLine: { lineStyle: { color: theme.border } },
        }
      : {
          type: "category",
          data: rows.map((row) => row.label),
          axisLabel: { color: theme.muted, rotate: rows.length > 9 ? 30 : 0 },
          axisLine: { lineStyle: { color: theme.border } },
        },
    yAxis: horizontal
      ? {
          type: "category",
          data: rows.map((row) => row.label),
          axisLabel: { color: theme.muted },
          axisLine: { lineStyle: { color: theme.border } },
        }
      : {
          type: "value",
          axisLabel: { color: theme.muted },
          splitLine: { lineStyle: { color: theme.border } },
        },
    series: [
      {
        type: "bar",
        data: rows.map((row) => row.value),
        barMaxWidth: 34,
        itemStyle: { borderRadius: horizontal ? [0, 5, 5, 0] : [5, 5, 0, 0] },
      },
    ],
  };
}

function waterfallOption(rows: ChartRow[], theme: ReturnType<typeof useChartTheme>): EChartsOption {
  let total = 0;
  const base = rows.map((row) => {
    const current = total;
    total += row.value ?? 0;
    return current;
  });
  return {
    color: ["transparent", theme.accent],
    aria: { enabled: true },
    tooltip: {
      trigger: "axis",
      backgroundColor: theme.surface,
      borderColor: theme.border,
      textStyle: { color: theme.text },
    },
    grid: { left: 48, right: 20, top: 22, bottom: 44 },
    xAxis: {
      type: "category",
      data: rows.map((row) => row.label),
      axisLabel: { color: theme.muted, rotate: 20 },
      axisLine: { lineStyle: { color: theme.border } },
    },
    yAxis: {
      type: "value",
      axisLabel: { color: theme.muted },
      splitLine: { lineStyle: { color: theme.border } },
    },
    series: [
      {
        name: "Cumulative start",
        type: "bar",
        stack: "running",
        data: base,
        itemStyle: { color: "transparent" },
        emphasis: { itemStyle: { color: "transparent" } },
      },
      {
        name: "Tickets",
        type: "bar",
        stack: "running",
        data: rows.map((row) => row.value),
        barMaxWidth: 32,
        itemStyle: { borderRadius: [4, 4, 0, 0] },
      },
    ],
  };
}

function donutOption(rows: ChartRow[], theme: ReturnType<typeof useChartTheme>): EChartsOption {
  return {
    color: PALETTE,
    aria: { enabled: true },
    tooltip: {
      trigger: "item",
      backgroundColor: theme.surface,
      borderColor: theme.border,
      textStyle: { color: theme.text },
    },
    legend: { bottom: 0, textStyle: { color: theme.muted } },
    series: [
      {
        type: "pie",
        radius: ["43%", "72%"],
        center: ["50%", "44%"],
        avoidLabelOverlap: true,
        label: { color: theme.text, formatter: "{b}: {d}%" },
        data: rows.map((row) => ({ name: row.label, value: row.value ?? 0 })),
      },
    ],
  };
}

function lineOption(
  tickets: Point[],
  sla: Point[],
  theme: ReturnType<typeof useChartTheme>,
  timezone: string,
): EChartsOption {
  const labels = tickets.map((point) =>
    new Intl.DateTimeFormat("en-IN", { day: "numeric", month: "short", timeZone: timezone }).format(
      new Date(point.at),
    ),
  );
  return {
    color: [theme.accent, theme.good],
    aria: { enabled: true },
    tooltip: {
      trigger: "axis",
      backgroundColor: theme.surface,
      borderColor: theme.border,
      textStyle: { color: theme.text },
    },
    legend: { data: ["Tickets", "First reply SLA met"], textStyle: { color: theme.muted } },
    grid: { left: 50, right: 50, top: 44, bottom: 36 },
    xAxis: {
      type: "category",
      data: labels,
      axisLabel: { color: theme.muted, hideOverlap: true },
      axisLine: { lineStyle: { color: theme.border } },
    },
    yAxis: [
      {
        type: "value",
        name: "Tickets",
        axisLabel: { color: theme.muted },
        splitLine: { lineStyle: { color: theme.border } },
      },
      {
        type: "value",
        name: "SLA %",
        min: 0,
        max: 100,
        axisLabel: { color: theme.muted, formatter: "{value}%" },
        splitLine: { show: false },
      },
    ],
    series: [
      { name: "Tickets", type: "bar", data: tickets.map((point) => point.value), barMaxWidth: 22 },
      {
        name: "First reply SLA met",
        type: "line",
        yAxisIndex: 1,
        smooth: true,
        data: sla.map((point) => point.value),
        symbolSize: 5,
      },
    ],
  };
}

function heatmapOption(
  xLabels: string[],
  yLabels: string[],
  values: Array<[number, number, number]>,
  theme: ReturnType<typeof useChartTheme>,
): EChartsOption {
  const max = Math.max(1, ...values.map(([, , value]) => value));
  return {
    aria: { enabled: true },
    tooltip: {
      position: "top",
      backgroundColor: theme.surface,
      borderColor: theme.border,
      textStyle: { color: theme.text },
    },
    grid: { left: 90, right: 24, top: 20, bottom: 46 },
    xAxis: {
      type: "category",
      data: xLabels,
      splitArea: { show: true },
      axisLabel: { color: theme.muted },
    },
    yAxis: {
      type: "category",
      data: yLabels,
      splitArea: { show: true },
      axisLabel: { color: theme.muted },
    },
    visualMap: {
      min: 0,
      max,
      calculable: true,
      orient: "horizontal",
      left: "center",
      bottom: 0,
      textStyle: { color: theme.muted },
      inRange: { color: ["#e6f2ef", "#62a79c", "#164e49"] },
    },
    series: [
      {
        type: "heatmap",
        data: values,
        label: { show: false },
        emphasis: { itemStyle: { shadowBlur: 10, shadowColor: "rgba(0,0,0,.25)" } },
      },
    ],
  };
}

function useDashboardQuery(query: AnalyticsQuery) {
  const kpis = useQuery({
    queryKey: ["analytics", "kpis", query],
    queryFn: async () => unwrap(await api.GET("/api/v1/analytics/kpis", { params: { query } })),
  });
  const tickets = useQuery({
    queryKey: ["analytics", "series", "tickets_created", query],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/analytics/series", {
          params: { query: { ...query, code: "tickets_created" } },
        }),
      ),
  });
  const sla = useQuery({
    queryKey: ["analytics", "series", "first_reply_sla_met", query],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/analytics/series", {
          params: { query: { ...query, code: "first_reply_sla_met" } },
        }),
      ),
  });
  const csat = useQuery({
    queryKey: ["analytics", "series", "csat_average", query],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/analytics/series", {
          params: { query: { ...query, code: "csat_average" } },
        }),
      ),
  });
  const priority = useQuery({
    queryKey: ["analytics", "breakdown", "priority", query],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/analytics/breakdown", {
          params: { query: { ...query, code: "tickets_created", dimension: "priority" } },
        }),
      ),
  });
  const channel = useQuery({
    queryKey: ["analytics", "breakdown", "channel", query],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/analytics/breakdown", {
          params: { query: { ...query, code: "tickets_created", dimension: "channel" } },
        }),
      ),
  });
  const categories = useQuery({
    queryKey: ["analytics", "breakdown", "category", query],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/analytics/breakdown", {
          params: { query: { ...query, code: "tickets_created", dimension: "category" } },
        }),
      ),
  });
  const departments = useQuery({
    queryKey: ["analytics", "breakdown", "department", query],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/analytics/breakdown", {
          params: { query: { ...query, code: "tickets_created", dimension: "department" } },
        }),
      ),
  });
  const slaByDepartment = useQuery({
    queryKey: ["analytics", "breakdown", "sla-department", query],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/analytics/breakdown", {
          params: { query: { ...query, code: "first_reply_sla_met", dimension: "department" } },
        }),
      ),
  });
  const closurePriority = useQuery({
    queryKey: ["analytics", "heatmap", "closure-priority", query],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/analytics/heatmap", {
          params: {
            query: {
              ...query,
              code: "tickets_created",
              row_dimension: "closure_code",
              column_dimension: "priority",
            },
          },
        }),
      ),
  });
  const busyHours = useQuery({
    queryKey: ["analytics", "heatmap", "busy-hours", query],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/analytics/heatmap", {
          params: {
            query: {
              ...query,
              code: "tickets_created",
              row_dimension: "weekday",
              column_dimension: "hour",
            },
          },
        }),
      ),
  });
  return {
    kpis,
    tickets,
    sla,
    csat,
    priority,
    channel,
    categories,
    departments,
    slaByDepartment,
    closurePriority,
    busyHours,
  };
}

export function DashboardPage() {
  const me = useMe();
  const [params, setParams] = useSearchParams();
  const theme = useChartTheme();
  const departmentId = params.get("department_id") ?? undefined;
  const timezoneQuery = useQuery({
    queryKey: ["business-hours", "tenant-default"],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/business-hours", {
          params: { query: {} },
        }),
      ),
  });
  const timezone = timezoneQuery.data?.timezone ?? "Asia/Kolkata";
  const preset = params.get("preset") ?? "30";
  const range = useMemo(() => {
    const fallback = defaultRange(preset, timezone);
    return { from: params.get("from") ?? fallback.from, to: params.get("to") ?? fallback.to };
  }, [params, preset, timezone]);
  const query: AnalyticsQuery = {
    from: range.from,
    to: range.to,
    grain: "day",
    department_id: departmentId,
    priority: params.get("priority") ?? undefined,
    channel: params.get("channel") ?? undefined,
    category_id: params.get("category_id") ?? undefined,
  };
  const data = useDashboardQuery(query);
  const departmentList = useDepartments();
  const versions = useVersions();
  const published = versions.data?.find((version) => version.status === "published");
  const tree = useVersion(published?.id ?? null);
  const [decompositionPath, setDecompositionPath] = useState<Record<string, string>>({});
  const [drillCode, setDrillCode] = useState<string | null>(null);
  const [drillFilters, setDrillFilters] = useState<DrillFilters>({});
  const drill = useQuery({
    queryKey: ["analytics", "tickets", drillCode, query, drillFilters],
    enabled: drillCode !== null,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/analytics/tickets", {
          params: {
            query: { ...query, ...drillFilters, code: drillCode ?? undefined, limit: 200 },
          },
        }),
      ),
  });
  const decomposition = useQuery({
    queryKey: ["analytics", "decomposition", decompositionPath, query],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/analytics/decomposition", {
          params: {
            query: { ...query, code: "tickets_created", path: JSON.stringify(decompositionPath) },
          },
        }),
      ),
  });

  function update(changes: Record<string, string | null>) {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    setParams(next);
  }

  function choosePreset(value: string) {
    const dates = defaultRange(value, timezone);
    update({ preset: value, from: dates.from, to: dates.to });
  }

  function chooseDate(key: "from" | "to", value: string) {
    const date = key === "to" ? addCalendarDays(value, 1) : value;
    const iso = localMidnight(date, timezone);
    update({ [key]: iso, preset: "custom" });
  }

  function openTickets(code: string, filters: DrillFilters = {}) {
    setDrillCode(code);
    setDrillFilters(filters);
  }

  const kpiItems = data.kpis.data?.items ?? [];
  const kpiByCode = new Map(kpiItems.map((item) => [item.code, item]));
  const items = (value: typeof data.priority.data): BreakdownItem[] => value?.items ?? [];
  const priorityRows = items(data.priority.data).map((item) => ({
    label: item.label,
    key: item.key,
    value: item.value,
  }));
  const channelRows = items(data.channel.data).map((item) => ({
    label: item.label,
    key: item.key,
    value: item.value,
  }));
  const categoryRows = items(data.categories.data).map((item) => ({
    label: item.label,
    key: item.key,
    value: item.value,
  }));
  const departmentRows = items(data.departments.data).map((item) => ({
    label: item.label,
    key: item.key,
    value: item.value,
  }));
  const slaDepartmentRows = items(data.slaByDepartment.data).map((item) => ({
    label: item.label,
    key: item.key,
    value: item.value,
  }));
  const ticketPoints = data.tickets.data?.points ?? [];
  const slaPoints = data.sla.data?.points ?? [];
  const csatPoints = data.csat.data?.points ?? [];
  const ticketSlaRows: ChartRow[] = [
    ...ticketPoints.map((point) => ({
      label: `${localDay(point.at, timezone)} · Tickets`,
      value: point.value ?? null,
    })),
    ...slaPoints.map((point) => ({
      label: `${localDay(point.at, timezone)} · SLA met %`,
      value: point.value ?? null,
    })),
  ];
  const csatRows: ChartRow[] = csatPoints.map((point) => ({
    label: new Intl.DateTimeFormat("en-IN", {
      day: "numeric",
      month: "short",
      timeZone: timezone,
    }).format(new Date(point.at)),
    value: point.value,
  }));
  const dayNames = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const busyCells = data.busyHours.data?.cells ?? [];
  const busyValues: Array<[number, number, number]> = busyCells.map((cell) => [
    Number(cell.column),
    Number(cell.row),
    Number(cell.value ?? 0),
  ]);
  const closureCells = data.closurePriority.data?.cells ?? [];
  const closureNames = [...new Set(closureCells.map((cell) => cell.row_label))];
  const closureValues: Array<[number, number, number]> = closureCells.map((cell) => [
    ["P1", "P2", "P3", "P4"].indexOf(cell.column_label),
    closureNames.indexOf(cell.row_label),
    Number(cell.value ?? 0),
  ]);
  const decompositionRows: ChartRow[] = (decomposition.data?.items ?? []).map((item) => ({
    label: item.label,
    key: item.key,
    value: item.value,
  }));
  const asOf = data.kpis.data?.data_as_of;
  const formattedAsOf = asOf
    ? new Intl.DateTimeFormat("en-IN", {
        dateStyle: "medium",
        timeStyle: "short",
        timeZone: timezone,
      }).format(new Date(asOf))
    : "—";

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div>
          <h1>Company overview</h1>
          <p>{me.tenant.name} · customer support performance</p>
        </div>
        <div className={styles.headerActions}>
          <span className={styles.asOf}>Data as of {formattedAsOf}</span>
          <Link className={styles.alertLink} to="/analytics/alerts">
            Alerts
          </Link>
        </div>
      </header>

      <Card>
        <div className={styles.filters}>
          <label>
            Period
            <select value={preset} onChange={(event) => choosePreset(event.target.value)}>
              <option value="7">Last 7 days</option>
              <option value="30">Last 30 days</option>
              <option value="90">Last 90 days</option>
              <option value="quarter">Quarter to date</option>
              <option value="ytd">Year to date</option>
              <option value="custom">Custom</option>
            </select>
          </label>
          <label>
            From
            <input
              type="date"
              value={dateValue(range.from, timezone)}
              onChange={(event) => chooseDate("from", event.target.value)}
            />
          </label>
          <label>
            To
            <input
              type="date"
              value={dateValue(range.to, timezone, true)}
              onChange={(event) => chooseDate("to", event.target.value)}
            />
          </label>
          <label>
            Department
            <select
              value={query.department_id ?? ""}
              onChange={(event) => update({ department_id: event.target.value || null })}
            >
              <option value="">All departments</option>
              {(departmentList.data ?? []).map((department) => (
                <option key={department.id} value={department.id}>
                  {department.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            Priority
            <select
              value={query.priority ?? ""}
              onChange={(event) => update({ priority: event.target.value || null })}
            >
              <option value="">All priorities</option>
              {["P1", "P2", "P3", "P4"].map((priority) => (
                <option key={priority}>{priority}</option>
              ))}
            </select>
          </label>
          <label>
            Channel
            <select
              value={query.channel ?? ""}
              onChange={(event) => update({ channel: event.target.value || null })}
            >
              <option value="">All channels</option>
              {["portal", "email", "chat", "api"].map((channel) => (
                <option key={channel}>{channel}</option>
              ))}
            </select>
          </label>
          <label>
            Category
            <select
              value={query.category_id ?? ""}
              onChange={(event) => update({ category_id: event.target.value || null })}
            >
              <option value="">All categories</option>
              {(tree.data?.nodes ?? [])
                .filter((node) => node.depth === 1)
                .map((node) => (
                  <option key={node.id} value={node.id}>
                    {node.title}
                  </option>
                ))}
            </select>
          </label>
        </div>
      </Card>

      {data.kpis.isError ? (
        <Card>
          <p role="alert">We couldn’t load the dashboard. Check your access and try again.</p>
        </Card>
      ) : null}
      {(kpiByCode.get("tickets_created")?.value ?? 0) === 0 && !data.kpis.isPending ? (
        <Card>
          <EmptyState
            icon="▦"
            title="Data appears after your first tickets"
            description="Create or import tickets to see your support performance here."
            action={<Link to="/tickets">Open tickets</Link>}
          />
        </Card>
      ) : (
        <div className={styles.kpiGrid}>
          {KPI_TILES.map((code) => {
            const item = kpiByCode.get(code);
            if (!item) return null;
            const spark = (item.sparkline ?? []).filter((value): value is number => value !== null);
            const sparkOption: EChartsOption = {
              animation: false,
              aria: { enabled: true },
              grid: { left: 0, right: 0, top: 3, bottom: 2 },
              xAxis: { type: "category", show: false, data: spark.map((_, index) => index) },
              yAxis: { type: "value", show: false, scale: true },
              series: [
                {
                  type: "line",
                  data: spark,
                  showSymbol: false,
                  smooth: true,
                  lineStyle: { color: theme.accent, width: 2 },
                  areaStyle: { color: `${theme.accent}22` },
                },
              ],
            };
            return (
              <button
                className={styles.kpiTile}
                type="button"
                key={code}
                onClick={() => openTickets(code)}
                aria-label={`Open tickets for ${item.name}`}
              >
                <span className={styles.kpiName}>{item.name}</span>
                <strong>{displayValue(item)}</strong>
                <span
                  className={styles.change}
                  data-direction={
                    item.change_percent == null
                      ? "flat"
                      : item.change_percent > 0
                        ? "up"
                        : item.change_percent < 0
                          ? "down"
                          : "flat"
                  }
                >
                  {item.change_percent == null
                    ? "No previous period"
                    : `${item.change_percent > 0 ? "+" : ""}${item.change_percent.toFixed(1)}% vs previous`}
                </span>
                <ReactEChartsCore
                  echarts={echarts}
                  option={sparkOption}
                  notMerge
                  lazyUpdate
                  style={{ height: 38, width: "100%" }}
                  aria-label={`${item.name} trend`}
                />
              </button>
            );
          })}
        </div>
      )}

      <div className={styles.chartGrid}>
        <ChartPanel
          title="Ticket volume and first reply SLA"
          summary="Daily ticket creation with the first reply SLA met rate on a second axis."
          rows={ticketSlaRows}
          option={lineOption(ticketPoints, slaPoints, theme, timezone)}
          onExport={() => downloadCsv("ticket-volume-and-sla", ticketSlaRows)}
          onSelect={() => openTickets("tickets_created")}
        />
        <ChartPanel
          title="Tickets by priority"
          summary="Ticket share across priority levels. Select a bar to filter the dashboard."
          rows={priorityRows}
          option={donutOption(priorityRows, theme)}
          onExport={() => downloadCsv("tickets-by-priority", priorityRows)}
          onSelect={(index) => {
            const row = priorityRows[index];
            if (row?.key) {
              update({ priority: row.key });
              openTickets("tickets_created", { priority: row.key });
            }
          }}
        />
        <ChartPanel
          title="Tickets by channel"
          summary="Ticket share by customer contact channel."
          rows={channelRows}
          option={donutOption(channelRows, theme)}
          onExport={() => downloadCsv("tickets-by-channel", channelRows)}
          onSelect={(index) => {
            const row = channelRows[index];
            if (row?.key) {
              update({ channel: row.key });
              openTickets("tickets_created", { channel: row.key });
            }
          }}
        />
        <ChartPanel
          title="Tickets by category"
          summary="Most common top-level issue categories."
          rows={categoryRows}
          option={barOption(categoryRows, theme, true)}
          onExport={() => downloadCsv("tickets-by-category", categoryRows)}
          onSelect={(index) => {
            const row = categoryRows[index];
            if (row?.key) {
              update({ category_id: row.key });
              openTickets("tickets_created", { category_id: row.key });
            }
          }}
        />
        <ChartPanel
          title="Department running total"
          summary="Ticket totals accumulate in a waterfall across departments for the selected period."
          rows={departmentRows}
          option={waterfallOption(departmentRows, theme)}
          onExport={() => downloadCsv("department-running-total", departmentRows)}
          onSelect={(index) => {
            const row = departmentRows[index];
            if (row?.key) {
              update({ department_id: row.key });
              openTickets("tickets_created", { department_id: row.key });
            }
          }}
        />
        <ChartPanel
          title="Decomposition tree"
          summary={`Explore category, department, priority and closure code. Current level: ${decomposition.data?.dimension ?? "category"}.`}
          rows={decompositionRows}
          option={barOption(decompositionRows, theme, true)}
          onExport={() => downloadCsv("decomposition-tree", decompositionRows)}
          onReset={() => setDecompositionPath({})}
          onSelect={(index) => {
            const row = decompositionRows[index];
            const level = decomposition.data?.dimension;
            if (row?.key && level === "closure_code") {
              openTickets("tickets_created", {
                category_id: decompositionPath.category,
                department_id: decompositionPath.department,
                priority: decompositionPath.priority,
                closure_code_id: row.key,
              });
            } else if (row?.key && level) {
              setDecompositionPath((path) => ({ ...path, [level]: row.key as string }));
            }
          }}
        />
        <ChartPanel
          title="Closure code by priority"
          summary="Ticket counts grouped by closure code and priority."
          rows={closureCells.map((cell) => ({
            label: `${cell.row_label} · ${cell.column_label}`,
            value: cell.value,
          }))}
          option={heatmapOption(["P1", "P2", "P3", "P4"], closureNames, closureValues, theme)}
          onExport={() =>
            downloadCsv(
              "closure-code-by-priority",
              closureCells.map((cell) => ({
                label: `${cell.row_label} · ${cell.column_label}`,
                value: cell.value,
              })),
            )
          }
          onSelect={(index) => {
            const cell = closureCells[index];
            if (cell) {
              update({ closure_code_id: cell.row, priority: cell.column });
              openTickets("tickets_created", {
                closure_code_id: cell.row,
                priority: cell.column,
              });
            }
          }}
        />
        <ChartPanel
          title="First reply SLA by department"
          summary="Department first reply SLA performance compared with the 90% target."
          rows={slaDepartmentRows}
          option={{
            ...barOption(slaDepartmentRows, theme),
            series: [
              {
                type: "bar",
                data: slaDepartmentRows.map((row) => row.value),
                barMaxWidth: 34,
                markLine: {
                  symbol: "none",
                  lineStyle: { color: theme.warn, type: "dashed" },
                  label: { formatter: "90% target", color: theme.warn },
                  data: [{ yAxis: 90 }],
                },
              },
            ],
            yAxis: {
              type: "value",
              min: 0,
              max: 100,
              axisLabel: { color: theme.muted, formatter: "{value}%" },
              splitLine: { lineStyle: { color: theme.border } },
            },
          }}
          onExport={() => downloadCsv("sla-by-department", slaDepartmentRows)}
          onSelect={(index) => {
            const row = slaDepartmentRows[index];
            if (row?.key) {
              update({ department_id: row.key });
              openTickets("first_reply_sla_met", { department_id: row.key });
            }
          }}
        />
        <ChartPanel
          title="CSAT trend"
          summary="Average customer satisfaction score by day."
          rows={csatRows}
          option={{
            color: [theme.accent],
            aria: { enabled: true },
            tooltip: { trigger: "axis" },
            grid: { left: 45, right: 18, top: 18, bottom: 38 },
            xAxis: {
              type: "category",
              data: csatRows.map((row) => row.label),
              axisLabel: { color: theme.muted },
            },
            yAxis: {
              type: "value",
              min: 1,
              max: 5,
              axisLabel: { color: theme.muted },
              splitLine: { lineStyle: { color: theme.border } },
            },
            series: [
              {
                type: "line",
                data: csatRows.map((row) => row.value),
                smooth: true,
                symbolSize: 5,
                areaStyle: { opacity: 0.08 },
              },
            ],
          }}
          onExport={() => downloadCsv("csat-trend", csatRows)}
          onSelect={() => openTickets("csat_average")}
        />
        <ChartPanel
          title="Busiest hours"
          summary="Ticket creation by tenant-local weekday and hour."
          rows={busyCells.map((cell) => ({
            label: `${cell.row_label} · ${cell.column_label}`,
            value: cell.value,
          }))}
          option={heatmapOption(
            Array.from({ length: 24 }, (_, hour) => String(hour)),
            dayNames,
            busyValues,
            theme,
          )}
          onExport={() =>
            downloadCsv(
              "busiest-hours",
              busyCells.map((cell) => ({
                label: `${cell.row_label} · ${cell.column_label}`,
                value: cell.value,
              })),
            )
          }
          onSelect={(index) => {
            const cell = busyCells[index];
            if (cell) {
              const weekday = Number(cell.row);
              const hour = Number(cell.column);
              setDrillCode("tickets_created");
              setDrillFilters({ weekday, hour });
            }
          }}
        />
      </div>

      {drillCode && (
        <div className={styles.modalBackdrop} role="presentation">
          <section
            className={styles.drillPanel}
            role="dialog"
            aria-modal="true"
            aria-labelledby="drill-title"
          >
            <header>
              <div>
                <h2 id="drill-title">Matching tickets</h2>
                <p>Showing up to 200 tickets for the selected dashboard filters.</p>
              </div>
              <button
                type="button"
                onClick={() => setDrillCode(null)}
                aria-label="Close ticket list"
              >
                ×
              </button>
            </header>
            {drill.isPending ? (
              <p role="status">Loading tickets…</p>
            ) : drill.isError ? (
              <p role="alert">We couldn’t load matching tickets.</p>
            ) : drill.data?.items.length ? (
              <ul className={styles.ticketList}>
                {drill.data.items.map((ticket) => (
                  <li key={ticket.id}>
                    <Link to={`/tickets/${ticket.id}`} onClick={() => setDrillCode(null)}>
                      <strong>{ticket.display_id}</strong>
                      <span>{ticket.subject}</span>
                      <span>
                        {ticket.status} · {ticket.priority} · {ticket.channel}
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState
                icon="⌕"
                title="No matching tickets"
                description="Try a wider date range or remove a filter."
              />
            )}
          </section>
        </div>
      )}
    </div>
  );
}
