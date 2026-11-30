import {
  applyTheme,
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
  useToast,
  type ThemePreference,
} from "@apuris/ui";
import { useState } from "react";

import styles from "./UiGallery.module.css";

const steps = [
  { id: "upload", label: "Upload tickets" },
  { id: "map", label: "Map columns" },
  { id: "validate", label: "Validate & import" },
  { id: "departments", label: "Departments" },
  { id: "sla", label: "SLA targets" },
];

export default function UiGallery() {
  const toast = useToast();
  const [theme, setTheme] = useState<ThemePreference>("system");
  const [step, setStep] = useState(2);

  return (
    <main className={styles.page}>
      <h1>Component gallery</h1>
      <div className={styles.row}>
        <Select
          label="Theme"
          value={theme}
          onChange={(e) => {
            const value = e.target.value as ThemePreference;
            setTheme(value);
            applyTheme(value);
          }}
          options={[
            { value: "system", label: "System" },
            { value: "light", label: "Light" },
            { value: "dark", label: "Dark" },
          ]}
        />
      </div>

      <Card title="Buttons and badges">
        <div className={styles.row}>
          <Button>Primary</Button>
          <Button variant="secondary">Secondary</Button>
          <Button variant="ghost">Ghost</Button>
          <Button variant="danger">Delete</Button>
          <Button loading>Saving</Button>
          <Button size="sm" onClick={() => toast.push({ title: "Saved", tone: "good" })}>
            Show toast
          </Button>
        </div>
        <div className={styles.row}>
          <Badge>Neutral</Badge>
          <Badge tone="accent">Accent</Badge>
          <Badge tone="good">Ready</Badge>
          <Badge tone="warn">Needs mapping</Badge>
          <Badge tone="crit">Failed</Badge>
        </div>
      </Card>

      <Card title="Form controls">
        <div className={styles.grid}>
          <Input label="Company name" placeholder="Tunewave" required />
          <Input label="Work email" error="Enter a valid email address." defaultValue="nope" />
          <Select
            label="Industry"
            placeholder="Choose…"
            options={[
              { value: "music", label: "Music streaming" },
              { value: "ecommerce", label: "E-commerce" },
            ]}
          />
          <Textarea label="Description" hint="One line: what this team handles." />
          <Checkbox label="Business hours only" />
        </div>
      </Card>

      <Card title="Stepper">
        <Stepper
          steps={steps}
          current={step}
          completed={steps.slice(0, step).map((s) => s.id)}
          onSelect={setStep}
        />
      </Card>

      <Table
        caption="Table"
        columns={[
          { key: "name", header: "Department" },
          { key: "tickets", header: "Tickets", align: "right" },
        ]}
        rows={[
          { name: "Billing", tickets: 4210 },
          { name: "Playback Engineering", tickets: 3120 },
        ]}
        rowKey={(r) => r.name}
      />

      <FileDropzone
        label="Upload past tickets"
        hint="CSV or XLSX, up to 100 MB"
        accept=".csv,.xlsx"
        maxSizeBytes={100 * 1024 * 1024}
        onFileSelected={(file) => toast.push({ title: `Selected ${file.name}` })}
      />

      <EmptyState
        icon="☁"
        title="No uploads yet"
        description="Upload your past tickets or start from an industry template."
        action={<Button variant="secondary">Use a starter template</Button>}
      />
    </main>
  );
}
