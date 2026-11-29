import { unwrap } from "@relay/api-client";
import { Badge, Button, Card, Checkbox, Markdown, Select, Textarea, useToast } from "@relay/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";

import { api } from "../../api";
import { useCan, useMe } from "../../auth/useAuth";
import pageStyles from "../Page.module.css";
import {
  formatDate,
  PRIORITY_OPTIONS,
  STATUS_LABELS,
  useDepartments,
  useMembers,
  type Status,
  type Ticket,
} from "./data";
import styles from "./Tickets.module.css";

export function TicketDetailPage() {
  const { ticketId = "" } = useParams();
  const ticket = useQuery({
    queryKey: ["tickets", ticketId],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/tickets/{ticket_id}", { params: { path: { ticket_id: ticketId } } }),
      ),
    retry: false,
  });
  if (ticket.isPending) return <p role="status">Loading…</p>;
  if (ticket.isError)
    return (
      <div className={pageStyles.page}>
        <h1>Ticket not found</h1>
        <Link to="/tickets">Back to tickets</Link>
      </div>
    );
  return <TicketView ticket={ticket.data} />;
}

function TicketView({ ticket: t }: { ticket: Ticket }) {
  const me = useMe();
  const canWrite = useCan("ticket:write");
  const toast = useToast();
  const queryClient = useQueryClient();
  const departments = useDepartments();
  const members = useMembers();
  const path = { params: { path: { ticket_id: t.id } } };
  const routingExplanation = t.routing_explanation as {
    terms?: string[];
    strategy?: string;
    similar_tickets?: { subject: string; department?: string | null; similarity: number }[];
  };

  const save = useMutation({
    mutationFn: async (change: () => Promise<unknown>) => change(),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["tickets"] }),
    onError: (e) => toast.push({ tone: "crit", title: e instanceof Error ? e.message : "Failed" }),
  });
  const move = (to: Status) =>
    save.mutate(async () =>
      unwrap(await api.POST("/api/v1/tickets/{ticket_id}/transition", { ...path, body: { to } })),
    );
  const assign = (assignee_id: string | null) =>
    save.mutate(async () =>
      unwrap(
        await api.POST("/api/v1/tickets/{ticket_id}/assign", { ...path, body: { assignee_id } }),
      ),
    );
  const update = (body: { department_id?: string; priority?: "P1" | "P2" | "P3" | "P4" }) =>
    save.mutate(async () =>
      unwrap(await api.PATCH("/api/v1/tickets/{ticket_id}", { ...path, body })),
    );
  const download = async (attachmentId: string) => {
    const { url } = unwrap(
      await api.GET("/api/v1/tickets/{ticket_id}/attachments/{attachment_id}/download", {
        params: { path: { ticket_id: t.id, attachment_id: attachmentId } },
      }),
    );
    window.open(url, "_blank", "noopener");
  };

  return (
    <div className={pageStyles.page}>
      <p>
        <Link to="/tickets">← Tickets</Link>
      </p>
      <header className={pageStyles.header}>
        <div>
          <h1>
            {t.display_id}: {t.subject}
          </h1>
          <p>
            <Badge tone="accent">{STATUS_LABELS[t.status]}</Badge> · {t.priority} · opened{" "}
            {formatDate(t.created_at)} via {t.channel}
          </p>
        </div>
      </header>

      <div className={styles.layout}>
        <div className={styles.main}>
          <Card>
            <h2 className={styles.cardTitle}>Request</h2>
            {t.issue_path.length > 0 && (
              <p className={pageStyles.muted}>{t.issue_path.join(" › ")}</p>
            )}
            <p className={styles.pre}>{t.description}</p>
            {t.steps_tried.length > 0 && (
              <>
                <h3 className={styles.subTitle}>Steps already tried</h3>
                <ul>
                  {t.steps_tried.map((s) => (
                    <li key={s}>{s}</li>
                  ))}
                </ul>
              </>
            )}
          </Card>

          <Card>
            <h2 className={styles.cardTitle}>Conversation</h2>
            {t.comments.length === 0 && <p className={pageStyles.muted}>No replies yet.</p>}
            <ol className={styles.thread}>
              {t.comments.map((c) => (
                <li key={c.id} className={c.is_internal ? styles.internal : styles.comment}>
                  <p className={styles.meta}>
                    {c.author_type === "customer" ? "Customer" : (c.author_name ?? "Staff")}
                    {c.is_internal && " · internal note"} · {formatDate(c.created_at)}
                  </p>
                  <Markdown>{c.body_md}</Markdown>
                </li>
              ))}
            </ol>
            {canWrite && t.status !== "closed" && <ReplyForm ticketId={t.id} />}
          </Card>

          {t.attachments.length > 0 && (
            <Card>
              <h2 className={styles.cardTitle}>Attachments</h2>
              <ul>
                {t.attachments.map((a) => (
                  <li key={a.id}>
                    <Button size="sm" variant="ghost" onClick={() => void download(a.id)}>
                      {a.original_name}
                    </Button>
                  </li>
                ))}
              </ul>
            </Card>
          )}

          <Card>
            <h2 className={styles.cardTitle}>History</h2>
            <ol className={styles.history}>
              {t.events.map((e) => (
                <li key={e.id}>
                  {formatDate(e.at)} · {e.actor_type} · {e.type}
                  {e.from_value || e.to_value
                    ? `: ${e.from_value ?? "—"} → ${e.to_value ?? "—"}`
                    : ""}
                </li>
              ))}
            </ol>
          </Card>
        </div>

        <div className={styles.side}>
          <Card>
            <h2 className={styles.cardTitle}>Customer</h2>
            <p>{t.customer?.full_name ?? "—"}</p>
            <p className={pageStyles.muted}>{t.customer?.email}</p>
          </Card>
          <Card>
            <h2 className={styles.cardTitle}>Work it</h2>
            {canWrite ? (
              <div className={styles.controls}>
                <div className={styles.buttons}>
                  {t.allowed_transitions.map((to) => (
                    <Button key={to} size="sm" variant="secondary" onClick={() => move(to)}>
                      {to === "in_progress" && t.status === "resolved"
                        ? "Reopen"
                        : `Move to ${STATUS_LABELS[to]}`}
                    </Button>
                  ))}
                </div>
                <Select
                  label="Assignee"
                  placeholder="Unassigned"
                  options={(members.data ?? [])
                    .filter((m) => m.is_active)
                    .map((m) => ({ value: m.id, label: m.full_name }))}
                  value={t.assignee?.id ?? ""}
                  onChange={(e) => assign(e.target.value || null)}
                />
                {t.assignee?.id !== me.user.id && (
                  <Button size="sm" variant="ghost" onClick={() => assign(me.user.id)}>
                    Assign to me
                  </Button>
                )}
                <Select
                  label="Department"
                  options={(departments.data ?? []).map((d) => ({ value: d.id, label: d.name }))}
                  value={t.department?.id ?? ""}
                  onChange={(e) => update({ department_id: e.target.value })}
                />
                <Select
                  label="Priority"
                  options={PRIORITY_OPTIONS}
                  value={t.priority}
                  onChange={(e) =>
                    update({ priority: e.target.value as "P1" | "P2" | "P3" | "P4" })
                  }
                />
              </div>
            ) : (
              <p className={pageStyles.muted}>You can view this ticket but not change it.</p>
            )}
          </Card>
          <Card>
            <h2 className={styles.cardTitle}>SLA</h2>
            {t.sla_timers.length === 0 && <p className={pageStyles.muted}>No SLA policy.</p>}
            <dl className={styles.facts}>
              {t.sla_timers.map((timer) => (
                <div key={timer.kind}>
                  <dt>{timer.kind === "first_response" ? "First reply due" : "Resolution due"}</dt>
                  <dd>
                    {formatDate(timer.due_at)}
                    {timer.met_at && " (met)"}
                  </dd>
                </div>
              ))}
              <div>
                <dt>Routed by</dt>
                <dd>
                  {t.routed_by}
                  {t.routing_confidence != null && ` (${Math.round(t.routing_confidence * 100)}%)`}
                </dd>
              </div>
            </dl>
            {routingExplanation.terms?.length ? (
              <details>
                <summary>Routing explanation</summary>
                <p>Model: {routingExplanation.strategy ?? "classifier"}</p>
                <p>Contributing terms: {routingExplanation.terms.join(", ")}</p>
                {!!routingExplanation.similar_tickets?.length && (
                  <ul>
                    {routingExplanation.similar_tickets.map((example, index) => (
                      <li key={`${example.subject}-${index}`}>
                        {example.subject} · {Math.round(example.similarity * 100)}% similar
                        {example.department ? ` · ${example.department}` : ""}
                      </li>
                    ))}
                  </ul>
                )}
              </details>
            ) : null}
          </Card>
        </div>
      </div>
    </div>
  );
}

function ReplyForm({ ticketId }: { ticketId: string }) {
  const queryClient = useQueryClient();
  const toast = useToast();
  const [body, setBody] = useState("");
  const [internal, setInternal] = useState(false);
  const send = useMutation({
    mutationFn: async () =>
      unwrap(
        await api.POST("/api/v1/tickets/{ticket_id}/comments", {
          params: { path: { ticket_id: ticketId } },
          body: { body_md: body.trim(), is_internal: internal },
        }),
      ),
    onSuccess: () => {
      setBody("");
      void queryClient.invalidateQueries({ queryKey: ["tickets"] });
    },
    onError: (e) => toast.push({ tone: "crit", title: e instanceof Error ? e.message : "Failed" }),
  });
  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (body.trim()) send.mutate();
  };
  return (
    <form className={styles.reply} onSubmit={onSubmit}>
      <Textarea
        label={internal ? "Internal note" : "Reply to customer"}
        rows={4}
        value={body}
        onChange={(e) => setBody(e.target.value)}
      />
      <Checkbox
        label="Internal note (the customer won't see it)"
        checked={internal}
        onChange={(e) => setInternal(e.target.checked)}
      />
      <div>
        <Button type="submit" loading={send.isPending}>
          {internal ? "Add note" : "Send reply"}
        </Button>
      </div>
    </form>
  );
}
