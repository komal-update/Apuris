import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { session } from "../../api";
import { ME, mockApi, signedIn } from "../../test/mockApi";
import { renderApp } from "../../test/render";
import { problemsWith, slaErrors } from "./validation";

afterEach(() => {
  vi.unstubAllGlobals();
  session.setAccessToken(null);
});

const summary = { tickets_imported: 0, departments: 0, sla_policies: 4 };
const baseState = {
  current_step: "upload",
  completed_steps: [],
  used_starter_template: false,
  starter_template_key: null,
  active_upload_id: null,
  summary,
};

const UPLOAD = {
  id: "up1",
  original_name: "tickets.csv",
  size_bytes: 2048,
  row_count: 3,
  status: "needs_mapping",
  column_mapping: null,
  validation_report: null,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  profile: {
    file_type: "csv",
    encoding: "utf-8",
    delimiter: ",",
    row_count: 3,
    columns: [
      { name: "Subject", examples: ["Charged twice", "Login"] },
      { name: "Description", examples: ["I was charged twice"] },
      { name: "Created", examples: ["2024-01-01 10:00"] },
    ],
    sample_rows: [],
    suggested_mapping: { Subject: "title", Description: "text", Created: "created_at" },
  },
};

describe("validation helpers", () => {
  it("requires ticket text and created time, each field once", () => {
    expect(problemsWith({ a: "text", b: "created_at" })).toEqual([]);
    expect(problemsWith({ a: "title", b: "title" })).toEqual([
      "Each field can be used once: Ticket title.",
      "Map a column to Ticket text.",
      "Map a column to Created time.",
    ]);
  });

  it("checks resolution is longer than first reply", () => {
    const ok = { firstHours: "1", resolutionHours: "8" };
    expect(slaErrors({ P1: ok, P2: ok, P3: ok, P4: ok })).toEqual({});
    const errors = slaErrors({
      P1: { firstHours: "8", resolutionHours: "4" },
      P2: { firstHours: "0", resolutionHours: "4" },
      P3: ok,
      P4: ok,
    });
    expect(errors).toEqual({
      P1: "Resolution must be longer than first reply.",
      P2: "Enter hours greater than zero.",
    });
  });
});

describe("onboarding wizard", () => {
  it("maps columns with examples and blocks a mapping without ticket text", async () => {
    const calls = mockApi({
      ...signedIn,
      "GET /api/v1/onboarding/state": () => ({
        body: {
          ...baseState,
          current_step: "map",
          completed_steps: ["upload"],
          active_upload_id: "up1",
        },
      }),
      "GET /api/v1/onboarding/uploads/up1": () => ({ body: UPLOAD }),
      "POST /api/v1/onboarding/uploads/up1/mapping": () => ({ body: UPLOAD }),
      "PATCH /api/v1/onboarding/state": () => ({
        body: {
          ...baseState,
          current_step: "validate",
          completed_steps: ["upload", "map"],
          active_upload_id: "up1",
        },
      }),
    });
    renderApp("/onboarding");
    expect(await screen.findByRole("heading", { name: "Map your columns" })).toBeInTheDocument();
    expect(screen.getByLabelText("Examples from Subject")).toHaveTextContent("Charged twice");
    const field = screen.getByLabelText("Field for column Description");
    expect(field).toHaveValue("text");

    await userEvent.selectOptions(field, "ignore");
    expect(screen.getByText("Map a column to Ticket text.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save mapping and continue" })).toBeDisabled();

    await userEvent.selectOptions(field, "text");
    await userEvent.click(screen.getByRole("button", { name: "Save mapping and continue" }));
    await waitFor(() =>
      expect(calls.find((c) => c.path === "/api/v1/onboarding/uploads/up1/mapping")?.body).toEqual({
        mapping: { Subject: "title", Description: "text", Created: "created_at" },
      }),
    );
    expect(await screen.findByRole("heading", { name: "Validate and import" })).toBeInTheDocument();
  });

  it("takes the startup path with a template", async () => {
    let state: Record<string, unknown> = baseState;
    mockApi({
      ...signedIn,
      "GET /api/v1/onboarding/state": () => ({ body: state }),
      "GET /api/v1/starter-templates": () => ({
        body: {
          items: [
            {
              key: "ecommerce",
              name: "E-commerce",
              description: "Shops",
              departments: [{ name: "Orders", description: "x" }],
            },
            {
              key: "saas",
              name: "SaaS",
              description: "Software",
              departments: [{ name: "Billing", description: "y" }],
            },
          ],
        },
      }),
      "POST /api/v1/starter-templates/ecommerce/apply": () => {
        state = {
          ...baseState,
          current_step: "departments",
          completed_steps: ["upload", "map", "validate"],
          used_starter_template: true,
          starter_template_key: "ecommerce",
        };
        return { body: { departments_created: 1, state } };
      },
      "GET /api/v1/departments": () => ({
        body: {
          items: [
            {
              id: "d1",
              name: "Orders",
              description: "x",
              email_alias: null,
              is_active: true,
              aliases: ["orders"],
              ticket_count: 0,
            },
          ],
        },
      }),
    });
    renderApp("/onboarding");
    await userEvent.click(await screen.findByRole("button", { name: "Skip: I'm a startup" }));
    await userEvent.click(await screen.findByRole("radio", { name: /E-commerce/ }));
    await userEvent.click(screen.getByRole("button", { name: "Use this template" }));
    expect(await screen.findByRole("heading", { name: "Departments" })).toBeInTheDocument();
    expect(await screen.findByLabelText(/^Name/)).toHaveValue("Orders");
    // The skipped data steps show as completed in the stepper.
    const stepper = screen.getByRole("navigation", { name: "Setup steps" });
    expect(within(stepper).getByText(/step 1 of 5, completed/)).toBeInTheDocument();
  });

  it("is read-only for viewers", async () => {
    mockApi({
      "POST /api/v1/auth/refresh": signedIn["POST /api/v1/auth/refresh"],
      "GET /api/v1/auth/me": () => ({
        body: {
          ...ME,
          roles: ["viewer"],
          permissions: ["onboarding:read", "team:read", "tenant:read"],
        },
      }),
      "GET /api/v1/onboarding/state": () => ({ body: baseState }),
    });
    renderApp("/onboarding");
    expect(await screen.findByText(/only owners and admins can change it/)).toBeInTheDocument();
    expect(screen.queryByText("Drop your ticket export here")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Continue to mapping" })).not.toBeInTheDocument();
  });

  it("shows the completion screen with counts", async () => {
    mockApi({
      ...signedIn,
      "GET /api/v1/onboarding/state": () => ({
        body: {
          ...baseState,
          current_step: "done",
          completed_steps: ["upload", "map", "validate", "departments", "sla"],
          summary: { tickets_imported: 17584, departments: 6, sla_policies: 4 },
        },
      }),
    });
    renderApp("/onboarding");
    expect(await screen.findByRole("heading", { name: "Setup complete" })).toBeInTheDocument();
    expect(screen.getByText("17,584")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Build issue tree (coming in Stage B)" }),
    ).toBeDisabled();
  });

  it("shows the validation report and offers rejected-row downloads", async () => {
    mockApi({
      ...signedIn,
      "GET /api/v1/onboarding/state": () => ({
        body: {
          ...baseState,
          current_step: "validate",
          completed_steps: ["upload", "map"],
          active_upload_id: "up1",
        },
      }),
      "GET /api/v1/onboarding/uploads/up1": () => ({
        body: {
          ...UPLOAD,
          status: "ready",
          validation_report: {
            rows_total: 10,
            rows_imported: 7,
            rows_rejected: 3,
            empty_text: 1,
            unparseable_dates: 1,
            duplicates: 1,
            unknown_priority: { count: 2, values: { ASAP: 2 } },
            departments: [{ value: "Billing", count: 5 }],
          },
        },
      }),
    });
    renderApp("/onboarding");
    expect(await screen.findByText("Rows in file")).toBeInTheDocument();
    expect(screen.getByText(/ASAP \(2\)/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "All rejected rows" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Duplicates" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "Billing" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Continue to departments" })).toBeEnabled();
  });

  it("saving SLA targets keeps settings the form doesn't show", async () => {
    const policy = (priority: string, first: number, resolution: number, bho: boolean) => ({
      id: priority,
      priority,
      first_response_mins: first,
      resolution_mins: resolution,
      business_hours_only: bho,
    });
    const calls = mockApi({
      ...signedIn,
      "GET /api/v1/onboarding/state": () => ({
        body: {
          ...baseState,
          current_step: "sla",
          completed_steps: ["upload", "map", "validate", "departments"],
        },
      }),
      "GET /api/v1/sla-policies": () => ({
        body: {
          items: [
            policy("P1", 60, 480, false),
            policy("P2", 240, 1440, true),
            policy("P3", 480, 4320, true),
            policy("P4", 1440, 7200, true),
          ],
        },
      }),
      "GET /api/v1/business-hours": () => ({
        body: {
          id: "bh1",
          timezone: "Asia/Kolkata",
          holidays: [],
          weekly_schedule: {
            mon: [
              { start: "09:00", end: "13:00" },
              { start: "14:00", end: "18:00" },
            ],
          },
        },
      }),
      "PUT /api/v1/sla-policies": () => ({ body: { items: [] } }),
      "PUT /api/v1/business-hours": () => ({ body: {} }),
      "PATCH /api/v1/onboarding/state": () => ({ body: { ...baseState, current_step: "done" } }),
    });
    renderApp("/onboarding");
    expect(await screen.findByText(/14:00–18:00 \(kept\)/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Save and finish setup" }));
    await waitFor(() =>
      expect(calls.some((c) => c.path === "/api/v1/business-hours" && c.method === "PUT")).toBe(
        true,
      ),
    );
    const sla = calls.find((c) => c.path === "/api/v1/sla-policies" && c.method === "PUT")!
      .body as { items: { priority: string; business_hours_only: boolean }[] };
    expect(sla.items.map((i) => [i.priority, i.business_hours_only])).toEqual([
      ["P1", false],
      ["P2", true],
      ["P3", true],
      ["P4", true],
    ]);
    const hours = calls.find((c) => c.path === "/api/v1/business-hours" && c.method === "PUT")!
      .body as { weekly_schedule: Record<string, unknown[]> };
    expect(hours.weekly_schedule.mon).toEqual([
      { start: "09:00", end: "13:00" },
      { start: "14:00", end: "18:00" },
    ]);
  });
});
