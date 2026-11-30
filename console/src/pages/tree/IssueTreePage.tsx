import { unwrap } from "@apuris/api-client";
import { Badge, Button, Card, EmptyState, Table, useToast } from "@apuris/ui";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import { api } from "../../api";
import { useCan } from "../../auth/useAuth";
import { errorMessage } from "../../lib/forms";
import { useDepartments } from "../onboarding/data";
import pageStyles from "../Page.module.css";
import {
  treeKeys,
  useActiveJob,
  useJob,
  useValidation,
  useVersion,
  useVersions,
  type Job,
  type Version,
} from "./data";
import { NodePanel } from "./NodePanel";
import styles from "./Tree.module.css";
import { TreeView } from "./TreeView";

const STAGES: Record<string, string> = {
  queued: "Waiting for a worker",
  loading: "Loading tickets",
  template: "Copying the starter tree",
  cleaning: "Cleaning ticket text",
  embedding: "Reading tickets (embeddings)",
  clustering: "Finding issues (clustering)",
  naming: "Naming topics",
  finishing: "Saving the draft",
  done: "Done",
};

export function IssueTreePage() {
  const canEdit = useCan("issue_tree:write");
  const versions = useVersions();
  const queryClient = useQueryClient();
  const toast = useToast();
  const draft = versions.data?.find((v) => v.status === "draft") ?? null;
  const published = versions.data?.find((v) => v.status === "published") ?? null;
  const [view, setView] = useState<"draft" | "published">("draft");
  const [selected, setSelected] = useState<string | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const active = useActiveJob();
  const job = useJob(jobId ?? active.data?.id ?? null);

  const shown = view === "draft" ? (draft ?? published) : (published ?? draft);
  const version = useVersion(shown?.id ?? null);
  const editable = canEdit && shown?.status === "draft";

  // When a job finishes, show its draft.
  useEffect(() => {
    if (job.data?.status === "succeeded" || job.data?.status === "failed") {
      void queryClient.invalidateQueries({ queryKey: treeKeys.versions });
      void queryClient.invalidateQueries({ queryKey: treeKeys.activeJob });
      if (job.data.status === "succeeded") setView("draft");
    }
  }, [job.data?.status, queryClient]);

  const refreshVersions = async (id?: string) => {
    await queryClient.invalidateQueries({ queryKey: treeKeys.versions });
    if (id) await queryClient.invalidateQueries({ queryKey: treeKeys.version(id) });
  };
  const fail = (what: string) => (error: unknown) =>
    toast.push({ title: what, description: errorMessage(error), tone: "crit" });

  const generate = useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/v1/issue-trees/generate")),
    onSuccess: (result) => setJobId(result.job.id),
    onError: fail("Couldn't start generation"),
  });
  const newDraft = useMutation({
    mutationFn: async () => unwrap(await api.POST("/api/v1/issue-trees/draft")),
    onSuccess: async () => {
      await refreshVersions();
      setView("draft");
      toast.push({ title: "New draft created from the published tree", tone: "good" });
    },
    onError: fail("Couldn't create a draft"),
  });

  const running = job.data && (job.data.status === "queued" || job.data.status === "running");
  const departments = useDepartments();
  const departmentName = useMemo(() => {
    const names = new Map((departments.data ?? []).map((d) => [d.id, d.name]));
    return (id: string | null | undefined) => (id ? (names.get(id) ?? null) : null);
  }, [departments.data]);

  const nodes = version.data?.nodes ?? [];
  const selectedNode = nodes.find((n) => n.id === selected) ?? null;

  return (
    <div className={styles.page}>
      <header className={pageStyles.header}>
        <div>
          <h1>Issue tree</h1>
          <p>
            The topics customers browse in your help centre: categories, groups and issues,
            generated from your past tickets.
            {!canEdit && " You can view the tree; only owners and admins can change it."}
          </p>
        </div>
        {canEdit && (
          <div className={pageStyles.row}>
            {published && (
              <Button
                variant="secondary"
                loading={newDraft.isPending}
                onClick={() => newDraft.mutate()}
              >
                New draft from published
              </Button>
            )}
            <Button
              loading={generate.isPending}
              disabled={Boolean(running)}
              onClick={() => {
                if (
                  draft &&
                  !window.confirm(
                    "Generate a new draft? The current draft is kept in the version list.",
                  )
                )
                  return;
                generate.mutate();
              }}
            >
              {versions.data?.length ? "Generate again" : "Generate tree"}
            </Button>
          </div>
        )}
      </header>

      {job.data && <JobProgress job={job.data} onDismiss={() => setJobId(null)} />}

      {versions.isPending ? (
        <p role="status">Loading…</p>
      ) : !versions.data?.length ? (
        <Card>
          <EmptyState
            title="No issue tree yet"
            description="Apuris groups your past tickets into the issues customers actually have. With fewer than 300 tickets you'll start from your industry's template."
            action={
              canEdit && !running ? (
                <Button onClick={() => generate.mutate()} loading={generate.isPending}>
                  Generate tree
                </Button>
              ) : undefined
            }
          />
        </Card>
      ) : (
        <>
          <div className={styles.toolbar}>
            <div className={styles.segmented} role="group" aria-label="Version shown">
              <button
                type="button"
                aria-pressed={shown?.status === "draft"}
                disabled={!draft}
                onClick={() => setView("draft")}
              >
                Draft{draft ? ` v${draft.version_no}` : ""}
              </button>
              <button
                type="button"
                aria-pressed={shown?.status === "published"}
                disabled={!published}
                onClick={() => setView("published")}
              >
                Published{published ? ` v${published.version_no}` : ""}
              </button>
            </div>
            {version.data && (
              <span className={styles.muted}>
                {version.data.source === "template" ? "From starter template" : "Generated"}
                {version.data.coverage_pct != null &&
                  ` · ${version.data.coverage_pct}% of past tickets covered`}
                {` · ${nodes.filter((n) => n.depth === 3 && n.is_active).length} active issues`}
              </span>
            )}
          </div>
          {shown?.status === "draft" && canEdit && (
            <PublishBar
              versionId={shown.id}
              onSelect={setSelected}
              onPublished={() => void refreshVersions(shown.id).then(() => setView("published"))}
            />
          )}
          {shown?.status === "published" && canEdit && (
            <p className={styles.notice}>
              The published tree is read-only. Use <strong>New draft from published</strong> to make
              changes.
            </p>
          )}
          <div className={styles.workspace}>
            <section aria-label="Tree" className={styles.treeColumn}>
              {version.isPending ? (
                <p role="status">Loading tree…</p>
              ) : (
                <TreeView
                  key={shown?.id}
                  versionId={shown?.id ?? ""}
                  nodes={nodes}
                  editable={editable}
                  selectedId={selected}
                  onSelect={setSelected}
                  departmentName={departmentName}
                />
              )}
            </section>
            <section aria-label="Details" className={styles.panelColumn}>
              {selectedNode && shown ? (
                <NodePanel
                  node={selectedNode}
                  nodes={nodes}
                  versionId={shown.id}
                  editable={editable}
                  departments={(departments.data ?? []).filter((d) => d.is_active)}
                  onSelect={setSelected}
                />
              ) : (
                <Card>
                  <p className={styles.muted}>
                    Select a topic to see its sample tickets, fix steps and defaults.
                    {editable &&
                      " Double-click a title to rename it; drag rows or use ↑ ↓ to reorder."}
                  </p>
                </Card>
              )}
            </section>
          </div>
          <VersionList
            versions={versions.data}
            canEdit={canEdit}
            onRestored={() => void refreshVersions().then(() => setView("draft"))}
          />
        </>
      )}
    </div>
  );
}

function JobProgress({ job, onDismiss }: { job: Job; onDismiss: () => void }) {
  const stage = STAGES[job.stage ?? ""] ?? job.stage ?? "Working";
  if (job.status === "failed") {
    return (
      <div className={styles.error} role="alert">
        <strong>Generation failed.</strong> {job.error}{" "}
        <button type="button" className={styles.linkButton} onClick={onDismiss}>
          Dismiss
        </button>
      </div>
    );
  }
  if (job.status === "succeeded") {
    return (
      <div className={styles.notice} role="status">
        New draft ready.{" "}
        <button type="button" className={styles.linkButton} onClick={onDismiss}>
          Dismiss
        </button>
      </div>
    );
  }
  return (
    <div className={styles.progress} role="status" aria-live="polite">
      <label htmlFor="tree-progress">
        {stage}… {Math.round(job.progress)}%
      </label>
      <progress id="tree-progress" max={100} value={job.progress} />
    </div>
  );
}

function PublishBar({
  versionId,
  onSelect,
  onPublished,
}: {
  versionId: string;
  onSelect: (id: string) => void;
  onPublished: () => void;
}) {
  const toast = useToast();
  const validation = useValidation(versionId, true);
  const [open, setOpen] = useState(false);
  const publish = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/api/v1/issue-trees/{version_id}/publish", {
          params: { path: { version_id: versionId } },
        }),
      ),
    onSuccess: (v) => {
      toast.push({
        title: `Published v${v.version_no}`,
        description: "Customers now see this tree.",
        tone: "good",
      });
      onPublished();
    },
    onError: (error) => {
      setOpen(true);
      void validation.refetch();
      toast.push({ title: "Can't publish yet", description: errorMessage(error), tone: "crit" });
    },
  });
  const problems = validation.data?.problems ?? [];
  return (
    <div className={styles.publishBar}>
      <div>
        {validation.isPending ? (
          <span role="status">Checking the draft…</span>
        ) : problems.length === 0 ? (
          <Badge tone="good">Ready to publish</Badge>
        ) : (
          <button
            type="button"
            className={styles.linkButton}
            aria-expanded={open}
            onClick={() => setOpen((o) => !o)}
          >
            {problems.length} {problems.length === 1 ? "thing blocks" : "things block"} publishing
          </button>
        )}
        {open && problems.length > 0 && (
          <ul className={styles.problems}>
            {problems.slice(0, 50).map((p, i) => (
              <li key={`${p.node_id}-${p.code}-${i}`}>
                {p.node_id ? (
                  <button
                    type="button"
                    className={styles.linkButton}
                    onClick={() => onSelect(p.node_id ?? "")}
                  >
                    {p.message}
                  </button>
                ) : (
                  p.message
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
      <Button
        loading={publish.isPending}
        disabled={problems.length > 0}
        onClick={() => publish.mutate()}
      >
        Publish
      </Button>
    </div>
  );
}

function VersionList({
  versions,
  canEdit,
  onRestored,
}: {
  versions: Version[];
  canEdit: boolean;
  onRestored: () => void;
}) {
  const toast = useToast();
  const restore = useMutation({
    mutationFn: async (id: string) =>
      unwrap(
        await api.POST("/api/v1/issue-trees/{version_id}/restore", {
          params: { path: { version_id: id } },
        }),
      ),
    onSuccess: (v) => {
      toast.push({ title: `Restored as draft v${v.version_no}`, tone: "good" });
      onRestored();
    },
    onError: (error) =>
      toast.push({ title: "Couldn't restore", description: errorMessage(error), tone: "crit" }),
  });
  const tone = { draft: "warn", published: "good", archived: "neutral" } as const;
  return (
    <Card headingLevel={2} title="Versions">
      <Table
        caption="Tree versions"
        hideCaption
        rows={versions}
        rowKey={(v) => v.id}
        columns={[
          { key: "no", header: "Version", render: (v) => `v${v.version_no}` },
          {
            key: "status",
            header: "Status",
            render: (v) => <Badge tone={tone[v.status]}>{v.status}</Badge>,
          },
          { key: "source", header: "Source", render: (v) => v.source },
          {
            key: "coverage",
            header: "Coverage",
            render: (v) => (v.coverage_pct != null ? `${v.coverage_pct}%` : "—"),
          },
          {
            key: "created",
            header: "Created",
            render: (v) => new Date(v.created_at).toLocaleString(),
          },
          {
            key: "actions",
            header: <span className={styles.visuallyHidden}>Actions</span>,
            align: "right",
            render: (v) =>
              canEdit && v.status !== "draft" ? (
                <Button
                  size="sm"
                  variant="ghost"
                  loading={restore.isPending && restore.variables === v.id}
                  onClick={() => restore.mutate(v.id)}
                >
                  Restore as draft
                </Button>
              ) : null,
          },
        ]}
      />
    </Card>
  );
}
