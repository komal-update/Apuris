import { ApiError, unwrap } from "@apuris/api-client";
import { Badge, Button, Card, Checkbox, Input, Select, Textarea, useToast } from "@apuris/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { api } from "../../api";
import { errorMessage } from "../../lib/forms";
import { useDepartments, useStateChange, type Department, type OnboardingState } from "./data";
import styles from "./Onboarding.module.css";

const key = ["onboarding", "departments"];

export function DepartmentsStep({ state, canEdit }: { state: OnboardingState; canEdit: boolean }) {
  const toast = useToast();
  const queryClient = useQueryClient();
  const departments = useDepartments();
  const advance = useStateChange();
  const [missing, setMissing] = useState<string[]>([]);
  const prefilled = useRef(false);
  const refresh = () => queryClient.invalidateQueries({ queryKey: key });
  const fail = (title: string) => (error: unknown) =>
    toast.push({ title, description: errorMessage(error), tone: "crit" });

  const prefill = useMutation({
    mutationFn: async (uploadId: string) =>
      unwrap(await api.POST("/api/v1/departments/prefill", { body: { upload_id: uploadId } })),
    onSuccess: (result) => queryClient.setQueryData(key, result.items),
    onError: fail("Couldn't read departments from the upload"),
  });

  // First visit after an import: create departments from the values found in the file.
  useEffect(() => {
    if (
      canEdit &&
      !prefilled.current &&
      departments.data?.length === 0 &&
      state.active_upload_id &&
      !state.used_starter_template
    ) {
      prefilled.current = true;
      prefill.mutate(state.active_upload_id);
    }
  }, [canEdit, departments.data, state.active_upload_id, state.used_starter_template, prefill]);

  const finish = () =>
    advance.mutate(
      { complete_step: "departments" },
      {
        onError: (error) => {
          const names =
            error instanceof ApiError
              ? (error.details.departments as string[] | undefined)
              : undefined;
          setMissing(names ?? []);
          fail("Not quite done")(error);
        },
      },
    );

  const list = departments.data ?? [];
  return (
    <div className={styles.stepBody}>
      <Card
        title="Departments"
        description="The teams tickets are routed to. Rename, merge or add them, and write a one-line description for each: Apuris uses it to route new tickets automatically."
      >
        {departments.isPending || prefill.isPending ? (
          <p role="status">Loading departments…</p>
        ) : list.length === 0 ? (
          <p className={styles.muted}>No departments yet. Add your first one below.</p>
        ) : (
          <div className={styles.stepBody}>
            {list.map((d) => (
              <DepartmentRow
                key={d.id}
                department={d}
                canEdit={canEdit}
                highlight={missing.includes(d.name)}
                onChanged={() => void refresh()}
              />
            ))}
          </div>
        )}
      </Card>
      {canEdit && <AddDepartment onAdded={() => void refresh()} />}
      {canEdit && list.length > 1 && (
        <MergeDepartments departments={list} onMerged={() => void refresh()} />
      )}
      <div className={styles.footer}>
        <Button
          variant="ghost"
          onClick={() =>
            advance.mutate({ current_step: state.used_starter_template ? "upload" : "validate" })
          }
        >
          Back
        </Button>
        {canEdit && (
          <Button loading={advance.isPending} onClick={finish}>
            Continue to SLA targets
          </Button>
        )}
      </div>
    </div>
  );
}

function DepartmentRow({
  department,
  canEdit,
  highlight,
  onChanged,
}: {
  department: Department;
  canEdit: boolean;
  highlight: boolean;
  onChanged: () => void;
}) {
  const toast = useToast();
  const [name, setName] = useState(department.name);
  const [description, setDescription] = useState(department.description);
  const [email, setEmail] = useState(department.email_alias ?? "");
  const [roundRobin, setRoundRobin] = useState(department.round_robin_enabled);
  const dirty =
    name !== department.name ||
    description !== department.description ||
    email !== (department.email_alias ?? "") ||
    roundRobin !== department.round_robin_enabled;

  const save = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.PATCH("/api/v1/departments/{department_id}", {
          params: { path: { department_id: department.id } },
          body: {
            name,
            description,
            email_alias: email || null,
            round_robin_enabled: roundRobin,
          },
        }),
      ),
    onSuccess: () => {
      toast.push({ title: `Saved ${name}`, tone: "good" });
      onChanged();
    },
    onError: (error) =>
      toast.push({ title: "Couldn't save", description: errorMessage(error), tone: "crit" }),
  });
  const remove = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.DELETE("/api/v1/departments/{department_id}", {
          params: { path: { department_id: department.id } },
        }),
      ),
    onSuccess: onChanged,
    onError: (error) =>
      toast.push({ title: "Couldn't delete", description: errorMessage(error), tone: "crit" }),
  });

  return (
    <form
      className={styles.dept}
      aria-label={`Department ${department.name}`}
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <Input
        label="Name"
        value={name}
        onChange={(e) => setName(e.target.value)}
        disabled={!canEdit}
        required
      />
      <Textarea
        label="Description"
        rows={2}
        value={description}
        onChange={(e) => setDescription(e.target.value)}
        disabled={!canEdit}
        required
        error={highlight && !description.trim() ? "Write a one-line description." : undefined}
        hint="What kinds of tickets this team handles."
      />
      <div className={styles.stepBody}>
        <Input
          label="Email alias"
          type="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          disabled={!canEdit}
          placeholder="billing@company.com"
        />
        <Checkbox
          label="Round-robin assignment"
          hint="Automatically assign new tickets to online agents with spare capacity."
          checked={roundRobin}
          onChange={(event) => setRoundRobin(event.target.checked)}
          disabled={!canEdit}
        />
        <div className={styles.deptMeta}>
          <span className={styles.small}>
            <Badge>{department.ticket_count.toLocaleString()} tickets</Badge>
          </span>
          {canEdit && (
            <span className={styles.chips}>
              <Button
                type="submit"
                size="sm"
                disabled={!dirty || !name.trim() || !description.trim()}
                loading={save.isPending}
              >
                Save
              </Button>
              <Button
                size="sm"
                variant="ghost"
                loading={remove.isPending}
                onClick={() => {
                  if (window.confirm(`Delete ${department.name}? Its tickets become unassigned.`))
                    remove.mutate();
                }}
              >
                Delete
              </Button>
            </span>
          )}
        </div>
        {department.aliases.length > 0 && (
          <p className={styles.small + " " + styles.muted}>
            Values in your file: {department.aliases.join(", ")}
          </p>
        )}
      </div>
    </form>
  );
}

function AddDepartment({ onAdded }: { onAdded: () => void }) {
  const toast = useToast();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const add = useMutation({
    mutationFn: async () =>
      unwrap(await api.POST("/api/v1/departments", { body: { name, description } })),
    onSuccess: () => {
      setName("");
      setDescription("");
      onAdded();
    },
    onError: (error) =>
      toast.push({
        title: "Couldn't add the department",
        description: errorMessage(error),
        tone: "crit",
      }),
  });
  return (
    <Card title="Add a department">
      <form
        className={styles.dept}
        onSubmit={(e) => {
          e.preventDefault();
          add.mutate();
        }}
      >
        <Input
          label="New department name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          required
        />
        <Textarea
          label="New department description"
          rows={2}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          required
        />
        <div>
          <Button
            type="submit"
            disabled={!name.trim() || !description.trim()}
            loading={add.isPending}
          >
            Add department
          </Button>
        </div>
      </form>
    </Card>
  );
}

function MergeDepartments({
  departments,
  onMerged,
}: {
  departments: Department[];
  onMerged: () => void;
}) {
  const toast = useToast();
  const [source, setSource] = useState("");
  const [target, setTarget] = useState("");
  const options = departments.map((d) => ({ value: d.id, label: d.name }));
  const merge = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/api/v1/departments/merge", {
          body: { source_id: source, target_id: target },
        }),
      ),
    onSuccess: (merged) => {
      toast.push({ title: `Merged into ${merged.name}`, tone: "good" });
      setSource("");
      setTarget("");
      onMerged();
    },
    onError: (error) =>
      toast.push({ title: "Couldn't merge", description: errorMessage(error), tone: "crit" }),
  });
  return (
    <Card
      title="Merge two departments"
      description="Tickets and file values from the first move to the second, and the first is removed."
    >
      <form
        className={styles.merge}
        onSubmit={(e) => {
          e.preventDefault();
          merge.mutate();
        }}
      >
        <Select
          label="Merge"
          placeholder="Choose…"
          options={options}
          value={source}
          onChange={(e) => setSource(e.target.value)}
        />
        <Select
          label="Into"
          placeholder="Choose…"
          options={options.filter((o) => o.value !== source)}
          value={target}
          onChange={(e) => setTarget(e.target.value)}
        />
        <Button
          type="submit"
          variant="secondary"
          disabled={!source || !target}
          loading={merge.isPending}
        >
          Merge
        </Button>
      </form>
    </Card>
  );
}
