import { unwrap } from "@relay/api-client";
import { Badge, Button, Card, Input, Select, Table } from "@relay/ui";
import { useInfiniteQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";

import { api } from "../../api";
import { useMe } from "../../auth/useAuth";
import pageStyles from "../Page.module.css";
import {
  formatDate,
  PRIORITY_OPTIONS,
  STATUS_LABELS,
  STATUS_OPTIONS,
  useDepartments,
  type Status,
} from "./data";
import styles from "./Tickets.module.css";

interface Filters {
  status: string;
  department_id: string;
  priority: string;
  assignee: string;
  created_from: string;
  q: string;
}

const EMPTY: Filters = {
  status: "",
  department_id: "",
  priority: "",
  assignee: "",
  created_from: "",
  q: "",
};

export function TicketListPage() {
  const me = useMe();
  const departments = useDepartments();
  const [filters, setFilters] = useState<Filters>(EMPTY);
  const set = (key: keyof Filters) => (value: string) => setFilters({ ...filters, [key]: value });

  const query = {
    status: (filters.status || undefined) as Status | undefined,
    department_id: filters.department_id || undefined,
    priority: (filters.priority || undefined) as "P1" | "P2" | "P3" | "P4" | undefined,
    assignee_id: filters.assignee === "me" ? me.user.id : undefined,
    unassigned: filters.assignee === "none" ? true : undefined,
    created_from: filters.created_from ? new Date(filters.created_from).toISOString() : undefined,
    q: filters.q.trim() || undefined,
  };
  const tickets = useInfiniteQuery({
    queryKey: ["tickets", query],
    initialPageParam: undefined as number | undefined,
    queryFn: async ({ pageParam }) =>
      unwrap(
        await api.GET("/api/v1/tickets", { params: { query: { ...query, cursor: pageParam } } }),
      ),
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const rows = tickets.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <div className={pageStyles.page}>
      <header className={pageStyles.header}>
        <div>
          <h1>Tickets</h1>
          <p>Customer requests, newest first.</p>
        </div>
      </header>
      <Card>
        <div className={styles.filters} role="search" aria-label="Filter tickets">
          <Input
            label="Search"
            placeholder="Ticket ID or text"
            value={filters.q}
            onChange={(e) => set("q")(e.target.value)}
          />
          <Select
            label="Status"
            placeholder="Any"
            options={STATUS_OPTIONS}
            value={filters.status}
            onChange={(e) => set("status")(e.target.value)}
          />
          <Select
            label="Department"
            placeholder="Any"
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
          <Input
            label="Created since"
            type="date"
            value={filters.created_from}
            onChange={(e) => set("created_from")(e.target.value)}
          />
        </div>
      </Card>
      <Card>
        <Table
          caption="Tickets"
          hideCaption
          rows={rows}
          rowKey={(t) => t.id}
          empty={tickets.isPending ? "Loading…" : "No tickets match."}
          columns={[
            {
              key: "id",
              header: "Ticket",
              render: (t) => <Link to={`/tickets/${t.id}`}>{t.display_id}</Link>,
            },
            { key: "subject", header: "Subject", render: (t) => t.subject },
            {
              key: "status",
              header: "Status",
              render: (t) => <Badge>{STATUS_LABELS[t.status]}</Badge>,
            },
            { key: "priority", header: "Priority", render: (t) => t.priority },
            { key: "department", header: "Department", render: (t) => t.department?.name ?? "—" },
            { key: "assignee", header: "Assignee", render: (t) => t.assignee?.name ?? "—" },
            { key: "created", header: "Created", render: (t) => formatDate(t.created_at) },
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
