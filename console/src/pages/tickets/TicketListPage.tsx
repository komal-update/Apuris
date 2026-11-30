import { unwrap, type Schemas } from "@apuris/api-client";
import { Badge, Button, Card, Checkbox, Input, Select, Table, useToast } from "@apuris/ui";
import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../../api";
import { useMe } from "../../auth/useAuth";
import pageStyles from "../Page.module.css";
import {
  PRIORITY_OPTIONS,
  STATUS_LABELS,
  STATUS_OPTIONS,
  useDepartments,
  useMembers,
  type Status,
} from "./data";
import { useTicketLive } from "./live";
import styles from "./Tickets.module.css";

type Ticket = Schemas["TicketSummary"];
interface Filters {
  status: string;
  department_id: string;
  priority: string;
  assignee: string;
  channel: string;
  created_from: string;
  q: string;
  low_confidence: boolean;
  risk_band: string;
}
const EMPTY: Filters = {
  status: "",
  department_id: "",
  priority: "",
  assignee: "",
  channel: "",
  created_from: "",
  q: "",
  low_confidence: false,
  risk_band: "",
};

function timeLeft(ticket: Ticket) {
  if (!ticket.first_reply_due_at || ticket.first_reply_breached) return "Overdue";
  const minutes =
    ticket.first_reply_remaining_minutes ??
    Math.round((new Date(ticket.first_reply_due_at).getTime() - Date.now()) / 60000);
  if (minutes <= 0) return "Overdue";
  return minutes < 60 ? `${minutes}m left` : `${Math.floor(minutes / 60)}h ${minutes % 60}m left`;
}

export function TicketListPage() {
  const me = useMe();
  const toast = useToast();
  const queryClient = useQueryClient();
  const departments = useDepartments();
  const members = useMembers();
  const [filters, setFilters] = useState<Filters>(EMPTY);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [bulkAction, setBulkAction] = useState("");
  const [bulkValue, setBulkValue] = useState("");
  const [viewName, setViewName] = useState("");
  const [sharedView, setSharedView] = useState(false);
  useTicketLive();
  const set = (key: keyof Filters) => (value: string | boolean) =>
    setFilters({ ...filters, [key]: value });
  const query = useMemo(
    () => ({
      status: (filters.status || undefined) as Status | undefined,
      department_id: filters.department_id || undefined,
      priority: (filters.priority || undefined) as "P1" | "P2" | "P3" | "P4" | undefined,
      assignee_id: filters.assignee === "me" ? me.user.id : undefined,
      unassigned: filters.assignee === "none" || undefined,
      channel: (filters.channel || undefined) as "portal" | "email" | "chat" | "api" | undefined,
      created_from: filters.created_from ? new Date(filters.created_from).toISOString() : undefined,
      q: filters.q.trim() || undefined,
      low_confidence: filters.low_confidence || undefined,
      risk_band: (filters.risk_band || undefined) as "low" | "medium" | "high" | undefined,
      open_only: !filters.status,
      sort: "risk" as const,
    }),
    [filters, me.user.id],
  );
  const tickets = useInfiniteQuery({
    queryKey: ["tickets", query],
    initialPageParam: undefined as number | undefined,
    queryFn: async ({ pageParam }) =>
      unwrap(
        await api.GET("/api/v1/tickets", { params: { query: { ...query, cursor: pageParam } } }),
      ),
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const rows = useMemo(
    () => tickets.data?.pages.flatMap((page) => page.items) ?? [],
    [tickets.data?.pages],
  );
  useEffect(() => {
    sessionStorage.setItem(
      "apuris.queue.ticketIds",
      JSON.stringify(rows.map((ticket) => ticket.id)),
    );
  }, [rows]);
  const views = useQuery({
    queryKey: ["saved-views"],
    queryFn: async () => unwrap(await api.GET("/api/v1/saved-views")),
  });
  const saveView = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/api/v1/saved-views", {
          body: {
            name: viewName,
            filters: { ...filters },
            sort: "risk",
            shared: sharedView,
            is_default: false,
          },
        }),
      ),
    onSuccess: () => {
      setViewName("");
      setSharedView(false);
      void queryClient.invalidateQueries({ queryKey: ["saved-views"] });
    },
    onError: (error) =>
      toast.push({ tone: "crit", title: error instanceof Error ? error.message : "Failed" }),
  });
  const bulk = useMutation({
    mutationFn: async () => {
      let reason: string | undefined;
      if (bulkAction === "department") {
        reason = window.prompt("Why are these tickets being moved?")?.trim() || undefined;
        if (!reason) throw new Error("A reroute reason is required.");
      }
      return unwrap(
        await api.POST("/api/v1/tickets/bulk", {
          body: {
            ticket_ids: [...selected],
            action: bulkAction as "assign" | "status" | "priority" | "department",
            value: bulkValue || null,
            reason,
            closure_code_id: null,
            resolution_note: null,
          },
        }),
      );
    },
    onSuccess: () => {
      setSelected(new Set());
      void queryClient.invalidateQueries({ queryKey: ["tickets"] });
    },
    onError: (error) =>
      toast.push({ tone: "crit", title: error instanceof Error ? error.message : "Failed" }),
  });
  const bulkOptions =
    bulkAction === "priority"
      ? PRIORITY_OPTIONS
      : bulkAction === "status"
        ? STATUS_OPTIONS.filter((item) => item.value !== "resolved")
        : bulkAction === "department"
          ? (departments.data ?? []).map((item) => ({ value: item.id, label: item.name }))
          : bulkAction === "assign"
            ? (members.data ?? []).map((item) => ({ value: item.id, label: item.full_name }))
            : [];

  return (
    <div className={pageStyles.page}>
      <header className={pageStyles.header}>
        <div>
          <h1>Queue</h1>
          <p>Open work ordered by the nearest first-reply deadline.</p>
        </div>
      </header>
      <Card>
        <div className={styles.viewBar}>
          <Select
            label="Saved view"
            placeholder="Default queue"
            options={(views.data ?? []).map((view) => ({ value: view.id, label: view.name }))}
            onChange={(event) => {
              const view = views.data?.find((item) => item.id === event.target.value);
              if (view) setFilters({ ...EMPTY, ...(view.filters as Partial<Filters>) });
            }}
          />
          <Input
            label="Save current view as"
            value={viewName}
            onChange={(event) => setViewName(event.target.value)}
          />
          {me.roles.some((role) => ["lead", "admin", "owner"].includes(role)) && (
            <Checkbox
              label="Shared"
              checked={sharedView}
              onChange={(event) => setSharedView(event.target.checked)}
            />
          )}
          <Button variant="secondary" disabled={!viewName.trim()} onClick={() => saveView.mutate()}>
            Save view
          </Button>
        </div>
        <div className={styles.filters} role="search" aria-label="Filter tickets">
          <Input
            label="Search"
            placeholder="Ticket ID or text"
            value={filters.q}
            onChange={(e) => set("q")(e.target.value)}
          />
          <Select
            label="Status"
            placeholder="Open"
            options={STATUS_OPTIONS}
            value={filters.status}
            onChange={(e) => set("status")(e.target.value)}
          />
          <Select
            label="Department"
            placeholder="My departments"
            options={(departments.data ?? []).map((d) => ({ value: d.id, label: d.name }))}
            value={filters.department_id}
            onChange={(e) => set("department_id")(e.target.value)}
          />
          <Select
            label="Priority"
            placeholder="Any"
            options={PRIORITY_OPTIONS}
            value={filters.priority}
            onChange={(e) => set("priority")(e.target.value)}
          />
          <Select
            label="Assignee"
            placeholder="Anyone"
            options={[
              { value: "me", label: "Me" },
              { value: "none", label: "Unassigned" },
            ]}
            value={filters.assignee}
            onChange={(e) => set("assignee")(e.target.value)}
          />
          <Select
            label="Channel"
            placeholder="Any"
            options={["portal", "email", "chat", "api"].map((value) => ({ value, label: value }))}
            value={filters.channel}
            onChange={(e) => set("channel")(e.target.value)}
          />
          <Select
            label="Risk band"
            placeholder="Any"
            options={["low", "medium", "high"].map((value) => ({ value, label: value }))}
            value={filters.risk_band}
            onChange={(e) => set("risk_band")(e.target.value)}
          />
          <Input
            label="Created since"
            type="date"
            value={filters.created_from}
            onChange={(e) => set("created_from")(e.target.value)}
          />
          <Checkbox
            label="Low-confidence routing"
            checked={filters.low_confidence}
            onChange={(e) => set("low_confidence")(e.target.checked)}
          />
        </div>
      </Card>
      {selected.size > 0 && (
        <Card>
          <div className={styles.bulkBar}>
            <strong>{selected.size} selected</strong>
            <Select
              label="Bulk action"
              placeholder="Choose"
              options={[
                { value: "assign", label: "Assign" },
                { value: "status", label: "Change status" },
                { value: "priority", label: "Change priority" },
                { value: "department", label: "Move department" },
              ]}
              value={bulkAction}
              onChange={(e) => {
                setBulkAction(e.target.value);
                setBulkValue("");
              }}
            />
            <Select
              label="Value"
              placeholder="Choose"
              options={bulkOptions}
              value={bulkValue}
              onChange={(e) => setBulkValue(e.target.value)}
            />
            <Button disabled={!bulkAction || !bulkValue} onClick={() => bulk.mutate()}>
              Apply
            </Button>
          </div>
        </Card>
      )}
      <Card>
        <Table
          caption="Risk-ordered ticket queue"
          hideCaption
          rows={rows}
          rowKey={(ticket) => ticket.id}
          empty={tickets.isPending ? "Loading…" : "No tickets match."}
          columns={[
            {
              key: "select",
              header: "Select",
              render: (ticket) => (
                <Checkbox
                  label={`Select ${ticket.display_id}`}
                  checked={selected.has(ticket.id)}
                  onChange={(e) => {
                    const next = new Set(selected);
                    if (e.target.checked) next.add(ticket.id);
                    else next.delete(ticket.id);
                    setSelected(next);
                  }}
                />
              ),
            },
            {
              key: "id",
              header: "ID",
              render: (ticket) => <Link to={`/tickets/${ticket.id}`}>{ticket.display_id}</Link>,
            },
            {
              key: "customer",
              header: "Customer / channel",
              render: (ticket) => (
                <span>
                  {ticket.customer?.full_name ?? ticket.customer?.email ?? "Customer"}
                  <small className={styles.secondary}> · {ticket.channel}</small>
                </span>
              ),
            },
            { key: "subject", header: "Issue / subject", render: (ticket) => ticket.subject },
            {
              key: "team",
              header: "Team / confidence",
              render: (ticket) => (
                <span>
                  {ticket.department?.name ?? "Triage"}
                  {ticket.routing_confidence != null && (
                    <span
                      className={styles.confidence}
                      aria-label={`${Math.round(ticket.routing_confidence * 100)}% routing confidence`}
                    >
                      <i style={{ width: `${ticket.routing_confidence * 100}%` }} />
                    </span>
                  )}
                </span>
              ),
            },
            { key: "priority", header: "Priority", render: (ticket) => ticket.priority },
            {
              key: "sla",
              header: "Time left",
              render: (ticket) => (
                <Badge tone={timeLeft(ticket) === "Overdue" ? "crit" : "warn"}>
                  {timeLeft(ticket)}
                </Badge>
              ),
            },
            {
              key: "risk",
              header: "Risk",
              render: (ticket) => (
                <Badge
                  tone={
                    ticket.sla_risk_band === "high"
                      ? "crit"
                      : ticket.sla_risk_band === "medium"
                        ? "warn"
                        : "neutral"
                  }
                  title={(ticket.sla_risk_drivers ?? []).map((driver) => driver.label).join(" · ")}
                  aria-label={`SLA breach risk: ${ticket.sla_risk_band ?? "scoring"} ${ticket.sla_risk_probability == null ? "" : `${Math.round(ticket.sla_risk_probability * 100)} percent`}`}
                >
                  {ticket.sla_risk_band
                    ? `${ticket.sla_risk_band} · ${Math.round((ticket.sla_risk_probability ?? 0) * 100)}%`
                    : "Scoring"}
                </Badge>
              ),
            },
            {
              key: "assignee",
              header: "Assignee",
              render: (ticket) => ticket.assignee?.name ?? "—",
            },
            {
              key: "status",
              header: "Status",
              render: (ticket) => <Badge>{STATUS_LABELS[ticket.status]}</Badge>,
            },
          ]}
        />
        {tickets.hasNextPage && (
          <Button
            variant="secondary"
            loading={tickets.isFetchingNextPage}
            onClick={() => void tickets.fetchNextPage()}
          >
            Load more
          </Button>
        )}
      </Card>
    </div>
  );
}
