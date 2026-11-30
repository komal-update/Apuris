import type { Schemas } from "@apuris/api-client";

import { TARGET_LABELS, type MappingTarget } from "./data";

export type Priority = Schemas["SlaPolicyIn"]["priority"];
export const PRIORITIES: Priority[] = ["P1", "P2", "P3", "P4"];

export interface Row {
  firstHours: string;
  resolutionHours: string;
}

export function problemsWith(mapping: Record<string, MappingTarget>): string[] {
  const used = Object.values(mapping).filter((t) => t !== "ignore");
  const problems: string[] = [];
  const twice = [...new Set(used.filter((t, i) => used.indexOf(t) !== i))];
  if (twice.length)
    problems.push(`Each field can be used once: ${twice.map((t) => TARGET_LABELS[t]).join(", ")}.`);
  if (!used.includes("text")) problems.push("Map a column to Ticket text.");
  if (!used.includes("created_at")) problems.push("Map a column to Created time.");
  return problems;
}

export function slaErrors(rows: Record<Priority, Row>): Partial<Record<Priority, string>> {
  const errors: Partial<Record<Priority, string>> = {};
  for (const p of PRIORITIES) {
    const first = Number(rows[p].firstHours);
    const resolution = Number(rows[p].resolutionHours);
    if (!(first > 0) || !(resolution > 0)) errors[p] = "Enter hours greater than zero.";
    else if (resolution <= first) errors[p] = "Resolution must be longer than first reply.";
  }
  return errors;
}
