import { unwrap } from "@apuris/api-client";
import {
  Badge,
  Button,
  Card,
  Checkbox,
  Input,
  Markdown,
  Select,
  Textarea,
  useToast,
} from "@apuris/ui";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api } from "../../api";
import { errorMessage } from "../../lib/forms";
import type { Department } from "../onboarding/data";
import {
  childrenOf,
  LEVEL_NAMES,
  PRIORITIES,
  sourceLabel,
  useNodeMove,
  useNodeUpdate,
  useSamples,
  useTreeRefresh,
  type Priority,
  type TreeNode,
} from "./data";
import styles from "./Tree.module.css";

const LEVEL_LABELS: Record<number, string> = { 1: "Category", 2: "Group", 3: "Issue" };

interface NodePanelProps {
  node: TreeNode;
  nodes: TreeNode[];
  versionId: string;
  editable: boolean;
  departments: Department[];
  onSelect: (id: string | null) => void;
}

export function NodePanel(props: NodePanelProps) {
  const { node } = props;
  const source = sourceLabel(node.source);
  return (
    <div className={styles.panel} aria-label={`Selected ${LEVEL_NAMES[node.depth]}`}>
      <Card
        headingLevel={2}
        title={node.title}
        description={
          <span className={styles.row}>
            <span>
              {LEVEL_LABELS[node.depth]} · {node.ticket_count.toLocaleString()} tickets
            </span>
            <Badge tone={source.tone}>{source.label}</Badge>
            {node.department_purity != null && (
              <span title="Share of this issue's tickets handled by its default team">
                {Math.round(node.department_purity * 100)}% team purity
              </span>
            )}
          </span>
        }
      >
        <Details
          key={`details-${node.id}-${node.title}-${node.description}-${node.default_department_id ?? ""}-${node.default_priority ?? ""}`}
          {...props}
        />
      </Card>
      {node.depth === 3 && <StepsEditor key={`steps-${node.id}`} {...props} />}
      {props.editable && <Restructure key={`move-${node.id}`} {...props} />}
      <Samples key={`samples-${node.id}`} {...props} />
    </div>
  );
}

function Details({ node, versionId, editable, departments }: NodePanelProps) {
  const toast = useToast();
  const update = useNodeUpdate(versionId);
  const [title, setTitle] = useState(node.title);
  const [description, setDescription] = useState(node.description);
  const [team, setTeam] = useState(node.default_department_id ?? "");
  const [priority, setPriority] = useState<string>(node.default_priority ?? "");
  const leaf = node.depth === 3;
  const dirty =
    title !== node.title ||
    description !== node.description ||
    (leaf &&
      (team !== (node.default_department_id ?? "") || priority !== (node.default_priority ?? "")));
  const save = () =>
    update.mutate(
      {
        id: node.id,
        body: {
          title: title.trim(),
          description: description.trim(),
          ...(leaf
            ? {
                default_department_id: team || null,
                default_priority: (priority || null) as Priority | null,
              }
            : {}),
        },
      },
      {
        onSuccess: () => toast.push({ title: "Saved", tone: "good" }),
        onError: (error) =>
          toast.push({ title: "Couldn't save", description: errorMessage(error), tone: "crit" }),
      },
    );
  return (
    <form
      className={styles.form}
      onSubmit={(e) => {
        e.preventDefault();
        save();
      }}
    >
      <Input
        label="Title"
        value={title}
        maxLength={120}
        required
        disabled={!editable}
        onChange={(e) => setTitle(e.target.value)}
        hint={
          leaf ? "Write it the way a customer would say it, e.g. “I was charged twice”." : undefined
        }
      />
      <Textarea
        label="Description"
        value={description}
        maxLength={1000}
        rows={2}
        disabled={!editable}
        onChange={(e) => setDescription(e.target.value)}
      />
      {leaf && (
        <div className={styles.twoCol}>
          <Select
            label="Default team"
            value={team}
            disabled={!editable}
            placeholder="Choose a team"
            options={departments.map((d) => ({ value: d.id, label: d.name }))}
            onChange={(e) => setTeam(e.target.value)}
          />
          <Select
            label="Default priority"
            value={priority}
            disabled={!editable}
            placeholder="None"
            options={PRIORITIES.map((p) => ({ value: p, label: p }))}
            onChange={(e) => setPriority(e.target.value)}
          />
        </div>
      )}
      {editable && (
        <div className={styles.row}>
          <Button
            type="submit"
            size="sm"
            disabled={!dirty || !title.trim()}
            loading={update.isPending}
          >
            Save details
          </Button>
        </div>
      )}
    </form>
  );
}

interface DraftStep {
  instruction_md: string;
  kb_article_id: string;
}

function StepsEditor({ node, versionId, editable }: NodePanelProps) {
  const toast = useToast();
  const refresh = useTreeRefresh(versionId);
  const articles = useQuery({
    queryKey: ["kb", "list"],
    queryFn: async () => unwrap(await api.GET("/api/v1/kb-articles")).items,
  });
  const initial: DraftStep[] = (node.steps ?? []).map((s) => ({
    instruction_md: s.instruction_md,
    kb_article_id: s.kb_article_id ?? "",
  }));
  const [steps, setSteps] = useState<DraftStep[]>(initial);
  const [preview, setPreview] = useState(false);
  useEffect(() => setSteps(initial), [node.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const save = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.PUT("/api/v1/issue-nodes/{node_id}/steps", {
          params: { path: { node_id: node.id } },
          body: {
            steps: steps
              .filter((s) => s.instruction_md.trim())
              .map((s) => ({
                instruction_md: s.instruction_md.trim(),
                kb_article_id: s.kb_article_id || null,
              })),
          },
        }),
      ),
    onSuccess: async () => {
      await refresh();
      toast.push({ title: "Fix steps saved and marked reviewed", tone: "good" });
    },
    onError: (error) =>
      toast.push({ title: "Couldn't save steps", description: errorMessage(error), tone: "crit" }),
  });
  const setStep = (i: number, patch: Partial<DraftStep>) =>
    setSteps((prev) => prev.map((s, j) => (j === i ? { ...s, ...patch } : s)));
  const options = (articles.data ?? []).map((a) => ({
    value: a.id,
    label: a.status === "published" ? a.title : `${a.title} (draft)`,
  }));
  return (
    <Card
      headingLevel={3}
      title="Fix steps"
      description="Up to three steps, written to the customer. Markdown works. Saving marks them reviewed."
      actions={
        node.needs_review ? (
          <Badge tone="warn">Needs review</Badge>
        ) : (
          <Badge tone="good">Reviewed</Badge>
        )
      }
    >
      <div className={styles.form}>
        {preview ? (
          <ol className={styles.previewSteps}>
            {steps.map((s, i) => (
              <li key={i}>
                <Markdown>{s.instruction_md || "_Empty step_"}</Markdown>
              </li>
            ))}
          </ol>
        ) : (
          steps.map((step, i) => (
            <fieldset key={i} className={styles.stepBox} disabled={!editable}>
              <legend>Step {i + 1}</legend>
              <Textarea
                label={`Step ${i + 1} instruction`}
                hideLabel
                rows={3}
                maxLength={4000}
                value={step.instruction_md}
                onChange={(e) => setStep(i, { instruction_md: e.target.value })}
              />
              <div className={styles.row}>
                <Select
                  label={`Step ${i + 1} article`}
                  hideLabel
                  value={step.kb_article_id}
                  placeholder="Link a KB article (optional)"
                  options={options}
                  onChange={(e) => setStep(i, { kb_article_id: e.target.value })}
                />
                {editable && (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    onClick={() => setSteps((prev) => prev.filter((_, j) => j !== i))}
                  >
                    Remove step {i + 1}
                  </Button>
                )}
              </div>
            </fieldset>
          ))
        )}
        <div className={styles.row}>
          {editable && steps.length < 3 && !preview && (
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() =>
                setSteps((prev) => [...prev, { instruction_md: "", kb_article_id: "" }])
              }
            >
              Add step
            </Button>
          )}
          <Button type="button" size="sm" variant="ghost" onClick={() => setPreview((p) => !p)}>
            {preview ? "Edit" : "Preview"}
          </Button>
          {editable && (
            <Button
              type="button"
              size="sm"
              loading={save.isPending}
              disabled={!steps.some((s) => s.instruction_md.trim())}
              onClick={() => save.mutate()}
            >
              Save steps
            </Button>
          )}
        </div>
      </div>
    </Card>
  );
}

function Restructure({ node, nodes, versionId, onSelect }: NodePanelProps) {
  const toast = useToast();
  const refresh = useTreeRefresh(versionId);
  const move = useNodeMove(versionId);
  const parents =
    node.depth > 1
      ? nodes.filter((n) => n.depth === node.depth - 1 && n.id !== node.parent_id)
      : [];
  const siblings = childrenOf(nodes, node.parent_id ?? null).filter((n) => n.id !== node.id);
  const [parent, setParent] = useState("");
  const [target, setTarget] = useState("");
  const fail = (what: string) => (error: unknown) =>
    toast.push({ title: what, description: errorMessage(error), tone: "crit" });
  const merge = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/api/v1/issue-nodes/merge", {
          body: { source_id: node.id, target_id: target },
        }),
      ),
    onSuccess: async (survivor) => {
      await refresh();
      onSelect(survivor.id);
      toast.push({ title: `Merged into “${survivor.title}”`, tone: "good" });
    },
    onError: fail("Couldn't merge"),
  });
  const remove = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.DELETE("/api/v1/issue-nodes/{node_id}", {
          params: { path: { node_id: node.id } },
        }),
      ),
    onSuccess: async () => {
      onSelect(null);
      await refresh();
      toast.push({ title: `Deleted “${node.title}”`, tone: "good" });
    },
    onError: fail("Couldn't delete"),
  });
  const child = node.depth === 3 ? "tickets and fix steps" : node.depth === 2 ? "issues" : "groups";
  return (
    <Card headingLevel={3} title="Restructure">
      <div className={styles.form}>
        {parents.length > 0 && (
          <div className={styles.inlineAction}>
            <Select
              label={`Move into another ${LEVEL_NAMES[node.depth - 1]}`}
              value={parent}
              placeholder={`Choose a ${LEVEL_NAMES[node.depth - 1]}`}
              options={parents.map((p) => ({ value: p.id, label: p.title }))}
              onChange={(e) => setParent(e.target.value)}
            />
            <Button
              size="sm"
              variant="secondary"
              disabled={!parent}
              loading={move.isPending}
              onClick={() =>
                move.mutate(
                  { id: node.id, parentId: parent, position: null },
                  { onSuccess: () => setParent(""), onError: fail("Couldn't move") },
                )
              }
            >
              Move
            </Button>
          </div>
        )}
        {siblings.length > 0 && (
          <div className={styles.inlineAction}>
            <Select
              label={`Merge into a sibling (its ${child} move there)`}
              value={target}
              placeholder="Choose what to keep"
              options={siblings.map((s) => ({ value: s.id, label: s.title }))}
              onChange={(e) => setTarget(e.target.value)}
            />
            <Button
              size="sm"
              variant="secondary"
              disabled={!target}
              loading={merge.isPending}
              onClick={() => merge.mutate()}
            >
              Merge
            </Button>
          </div>
        )}
        <div>
          <Button
            size="sm"
            variant="danger"
            loading={remove.isPending}
            onClick={() => {
              if (window.confirm(`Delete “${node.title}” and everything under it?`))
                remove.mutate();
            }}
          >
            Delete {LEVEL_NAMES[node.depth]}
          </Button>
        </div>
      </div>
    </Card>
  );
}

function Samples({ node, versionId, editable, departments, onSelect }: NodePanelProps) {
  const toast = useToast();
  const samples = useSamples(node.id);
  const refresh = useTreeRefresh(versionId);
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [title, setTitle] = useState("");
  const names = new Map(departments.map((d) => [d.id, d.name]));
  const split = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/api/v1/issue-nodes/{node_id}/split", {
          params: { path: { node_id: node.id } },
          body: { ticket_ids: [...chosen], title: title.trim() },
        }),
      ),
    onSuccess: async (created) => {
      setChosen(new Set());
      setTitle("");
      await refresh();
      onSelect(created.id);
      toast.push({ title: `Created “${created.title}”`, tone: "good" });
    },
    onError: (error) =>
      toast.push({ title: "Couldn't split", description: errorMessage(error), tone: "crit" }),
  });
  const canSplit = editable && node.depth === 3;
  return (
    <Card
      headingLevel={3}
      title="Sample tickets"
      description="Ten past tickets from this node, closest to its centre first. Do they belong together?"
    >
      {samples.isPending ? (
        <p role="status">Loading tickets…</p>
      ) : !samples.data?.length ? (
        <p className={styles.muted}>
          No tickets: this node was added by hand or comes from a template.
        </p>
      ) : (
        <div className={styles.form}>
          <ul className={styles.samples}>
            {samples.data.map((t) => (
              <li key={t.id} className={styles.sample}>
                {canSplit ? (
                  <Checkbox
                    label={<strong>{t.subject || "(no subject)"}</strong>}
                    checked={chosen.has(t.id)}
                    onChange={(e) =>
                      setChosen((prev) => {
                        const next = new Set(prev);
                        if (e.target.checked) next.add(t.id);
                        else next.delete(t.id);
                        return next;
                      })
                    }
                  />
                ) : (
                  <strong>{t.subject || "(no subject)"}</strong>
                )}
                <p className={styles.sampleBody}>{t.body}</p>
                <span className={styles.muted}>
                  {names.get(t.department_id ?? "") ?? "No team"} · {t.priority ?? "—"} ·{" "}
                  {new Date(t.opened_at).toLocaleDateString()}
                </span>
              </li>
            ))}
          </ul>
          {canSplit && (
            <div className={styles.inlineAction}>
              <Input
                label={`Split ${chosen.size || "the selected"} ticket${chosen.size === 1 ? "" : "s"} into a new issue`}
                placeholder="New issue title"
                value={title}
                maxLength={120}
                onChange={(e) => setTitle(e.target.value)}
              />
              <Button
                size="sm"
                variant="secondary"
                disabled={!chosen.size || !title.trim()}
                loading={split.isPending}
                onClick={() => split.mutate()}
              >
                Split
              </Button>
            </div>
          )}
        </div>
      )}
    </Card>
  );
}
