import { unwrap, type Schemas } from "@apuris/api-client";
import { useQuery } from "@tanstack/react-query";

import { api } from "../../api";

export type Ticket = Schemas["TicketDetail"];
export type Status = Schemas["TransitionIn"]["to"];

export const STATUS_LABELS: Record<Status, string> = {
  submitted: "Submitted",
  with_team: "With team",
  in_progress: "In progress",
  waiting_on_customer: "Waiting on customer",
  resolved: "Resolved",
  closed: "Closed",
};

export const STATUS_OPTIONS = Object.entries(STATUS_LABELS).map(([value, label]) => ({
  value,
  label,
}));
export const PRIORITY_OPTIONS = ["P1", "P2", "P3", "P4"].map((p) => ({ value: p, label: p }));

export function useDepartments() {
  return useQuery({
    queryKey: ["departments"],
    queryFn: async () => unwrap(await api.GET("/api/v1/departments")).items,
  });
}

export function useMembers() {
  return useQuery({
    queryKey: ["team", "members"],
    queryFn: async () => unwrap(await api.GET("/api/v1/team/members")).items,
  });
}

export function formatDate(iso: string | null | undefined) {
  return iso
    ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })
    : "—";
}
