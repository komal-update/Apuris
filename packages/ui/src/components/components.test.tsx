import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import {
  Badge,
  Button,
  Card,
  Checkbox,
  EmptyState,
  FileDropzone,
  Input,
  Select,
  Stepper,
  Table,
  Textarea,
  ToastProvider,
  useToast,
} from "../index";

describe("Button", () => {
  it("defaults to type=button and fires onClick", async () => {
    const onClick = vi.fn();
    render(<Button onClick={onClick}>Save</Button>);
    const btn = screen.getByRole("button", { name: "Save" });
    expect(btn).toHaveAttribute("type", "button");
    await userEvent.click(btn);
    expect(onClick).toHaveBeenCalledOnce();
  });

  it("is disabled and busy while loading", () => {
    render(<Button loading>Saving</Button>);
    const btn = screen.getByRole("button", { name: "Saving" });
    expect(btn).toBeDisabled();
    expect(btn).toHaveAttribute("aria-busy", "true");
  });
});

describe("form fields", () => {
  it("Input is labelled and wires hint and error", () => {
    render(<Input label="Work email" hint="We'll send a link" error="Required" required />);
    const input = screen.getByLabelText(/Work email/);
    expect(input).toBeRequired();
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAccessibleDescription("We'll send a link Required");
    expect(screen.getByRole("alert")).toHaveTextContent("Required");
  });

  it("Input keeps an accessible name when the label is hidden", () => {
    render(<Input label="Search" hideLabel />);
    expect(screen.getByRole("textbox", { name: "Search" })).toBeInTheDocument();
  });

  it("Textarea is labelled", () => {
    render(<Textarea label="Description" />);
    expect(screen.getByRole("textbox", { name: "Description" })).toBeInTheDocument();
  });

  it("Select renders options and placeholder", async () => {
    const onChange = vi.fn();
    render(
      <Select
        label="Priority"
        placeholder="Choose…"
        options={[
          { value: "P1", label: "P1" },
          { value: "P2", label: "P2" },
        ]}
        onChange={onChange}
      />,
    );
    const select = screen.getByRole("combobox", { name: "Priority" });
    await userEvent.selectOptions(select, "P2");
    expect(select).toHaveValue("P2");
    expect(screen.getAllByRole("option")).toHaveLength(3);
  });

  it("Checkbox toggles via its label", async () => {
    render(<Checkbox label="Business hours only" />);
    const box = screen.getByRole("checkbox", { name: "Business hours only" });
    await userEvent.click(screen.getByText("Business hours only"));
    expect(box).toBeChecked();
  });
});

describe("Card, Badge, EmptyState", () => {
  it("Card renders a heading at the requested level", () => {
    render(
      <Card title="Departments" description="Six found" headingLevel={3}>
        body
      </Card>,
    );
    expect(screen.getByRole("heading", { level: 3, name: "Departments" })).toBeInTheDocument();
  });

  it("Badge applies tone class", () => {
    render(<Badge tone="crit">Failed</Badge>);
    expect(screen.getByText("Failed").className).toMatch(/crit/);
  });

  it("EmptyState shows title and action", () => {
    render(<EmptyState title="No uploads yet" action={<Button>Upload</Button>} />);
    expect(screen.getByRole("heading", { name: "No uploads yet" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Upload" })).toBeInTheDocument();
  });
});

describe("Table", () => {
  const columns = [
    { key: "name", header: "Name" },
    { key: "count", header: "Tickets", align: "right" as const },
  ];

  it("renders header cells and rows", () => {
    render(
      <Table
        caption="Departments"
        columns={columns}
        rows={[{ name: "Billing", count: 12 }]}
        rowKey={(r) => r.name}
      />,
    );
    expect(screen.getByRole("table", { name: "Departments" })).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "Tickets" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "12" })).toBeInTheDocument();
  });

  it("shows the empty message", () => {
    render(<Table caption="x" columns={columns} rows={[]} rowKey={() => 1} empty="None" />);
    expect(screen.getByText("None")).toBeInTheDocument();
  });
});

describe("Stepper", () => {
  const steps = [
    { id: "upload", label: "Upload" },
    { id: "map", label: "Map columns" },
    { id: "validate", label: "Validate" },
  ];

  it("marks the current step and only lets you jump to reached steps", async () => {
    const onSelect = vi.fn();
    render(<Stepper steps={steps} current={1} completed={["upload"]} onSelect={onSelect} />);
    const current = screen.getByRole("button", { name: /Map columns/ });
    expect(current).toHaveAttribute("aria-current", "step");
    expect(screen.queryByRole("button", { name: /Validate/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Upload/ }));
    expect(onSelect).toHaveBeenCalledWith(0);
  });

  it("is keyboard operable", async () => {
    const onSelect = vi.fn();
    render(<Stepper steps={steps} current={1} completed={["upload"]} onSelect={onSelect} />);
    await userEvent.tab();
    expect(screen.getByRole("button", { name: /Upload/ })).toHaveFocus();
    await userEvent.keyboard("{Enter}");
    expect(onSelect).toHaveBeenCalledWith(0);
  });
});

describe("Toast", () => {
  function Trigger() {
    const toast = useToast();
    return <Button onClick={() => toast.push({ title: "Saved", tone: "good" })}>Go</Button>;
  }

  it("shows in a live region and auto-dismisses", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(
      <ToastProvider>
        <Trigger />
      </ToastProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: "Go" }));
    expect(screen.getByRole("status")).toHaveTextContent("Saved");
    act(() => {
      vi.advanceTimersByTime(5100);
    });
    expect(screen.queryByText("Saved")).not.toBeInTheDocument();
    vi.useRealTimers();
  });

  it("can be dismissed", async () => {
    render(
      <ToastProvider>
        <Trigger />
      </ToastProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: "Go" }));
    await userEvent.click(screen.getByRole("button", { name: "Dismiss notification" }));
    expect(screen.queryByText("Saved")).not.toBeInTheDocument();
  });

  it("throws outside a provider", () => {
    const spy = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(() => render(<Trigger />)).toThrow(/ToastProvider/);
    spy.mockRestore();
  });
});

describe("FileDropzone", () => {
  it("accepts a valid file via the keyboard-reachable input", async () => {
    const onFile = vi.fn();
    render(<FileDropzone label="Upload tickets" accept=".csv,.xlsx" onFileSelected={onFile} />);
    const input = screen.getByLabelText(/Upload tickets/);
    await userEvent.tab();
    expect(input).toHaveFocus();
    const file = new File(["a,b\n1,2"], "tickets.csv", { type: "text/csv" });
    await userEvent.upload(input, file);
    expect(onFile).toHaveBeenCalledWith(file);
  });

  it("rejects wrong type and oversize files", async () => {
    const onFile = vi.fn();
    render(
      <FileDropzone
        label="Upload tickets"
        accept=".csv"
        maxSizeBytes={4}
        onFileSelected={onFile}
      />,
    );
    const input = screen.getByLabelText(/Upload tickets/);
    await userEvent.upload(input, new File(["x"], "notes.txt"), { applyAccept: false });
    expect(screen.getByRole("alert")).toHaveTextContent(/isn't supported/);
    await userEvent.upload(input, new File(["toolong"], "big.csv"));
    expect(screen.getByRole("alert")).toHaveTextContent(/larger than 4 B/);
    expect(onFile).not.toHaveBeenCalled();
  });
});
