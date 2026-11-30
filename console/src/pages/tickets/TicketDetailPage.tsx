import { unwrap, type Schemas } from "@apuris/api-client";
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
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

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
import { useTicketLive } from "./live";

async function uploadAttachment(file: File): Promise<Schemas["FileRefIn"]> {
  const presigned = unwrap(
    await api.POST("/api/v1/tickets/attachments/presign", {
      body: { filename: file.name, size_bytes: file.size },
    }),
  );
  const form = new FormData();
  for (const [key, value] of Object.entries(presigned.fields)) form.append(key, value);
  form.append("file", file);
  const response = await fetch(presigned.url, { method: "POST", body: form });
  if (!response.ok) throw new Error(`Couldn't upload ${file.name}.`);
  return { file_key: presigned.file_key, original_name: file.name };
}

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
  const navigate = useNavigate();
  const me = useMe();
  const canWrite = useCan("ticket:write");
  const toast = useToast();
  const queryClient = useQueryClient();
  const departments = useDepartments();
  const members = useMembers();
  const live = useTicketLive(t.id, me.user.id);
  const [closureCode, setClosureCode] = useState("");
  const [resolutionNote, setResolutionNote] = useState("");
  const [linkedTicketId, setLinkedTicketId] = useState("");
  const closureCodes = useQuery({
    queryKey: ["closure-codes"],
    queryFn: async () => unwrap(await api.GET("/api/v1/tickets/closure-codes")),
  });
  const macros = useQuery({
    queryKey: ["macros"],
    queryFn: async () => unwrap(await api.GET("/api/v1/macros")),
  });
  const path = { params: { path: { ticket_id: t.id } } };
  const routingExplanation = t.routing_explanation as {
    terms?: string[];
    strategy?: string;
    similar_tickets?: { subject: string; department?: string | null; similarity: number }[];
  };
  const predictedDepartment = (departments.data ?? []).find(
    (department) => department.id === t.predicted_department_id,
  );

  const save = useMutation({
    mutationFn: async (change: () => Promise<unknown>) => change(),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["tickets"] }),
    onError: (e) => toast.push({ tone: "crit", title: e instanceof Error ? e.message : "Failed" }),
  });
  const move = (to: Status) =>
    save.mutate(async () =>
      unwrap(
        await api.POST("/api/v1/tickets/{ticket_id}/transition", {
          ...path,
          body: {
            to,
            closure_code_id: to === "resolved" ? closureCode || null : null,
            resolution_note: to === "resolved" ? resolutionNote || null : null,
          },
        }),
      ),
    );
  const assign = (assignee_id: string | null) =>
    save.mutate(async () =>
      unwrap(
        await api.POST("/api/v1/tickets/{ticket_id}/assign", { ...path, body: { assignee_id } }),
      ),
    );
  const update = (body: { department_id?: string; priority?: "P1" | "P2" | "P3" | "P4" }) =>
    save.mutate(async () =>
      unwrap(
        await api.PATCH("/api/v1/tickets/{ticket_id}", {
          ...path,
          body: {
            ...body,
            reason: body.department_id
              ? window.prompt("Why are you rerouting this ticket?")?.trim() || undefined
              : undefined,
          },
        }),
      ),
    );
  const download = async (attachmentId: string) => {
    const { url } = unwrap(
      await api.GET("/api/v1/tickets/{ticket_id}/attachments/{attachment_id}/download", {
        params: { path: { ticket_id: t.id, attachment_id: attachmentId } },
      }),
    );
    window.open(url, "_blank", "noopener");
  };
  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement;
      if (target.matches("input, textarea, select, [contenteditable=true]")) return;
      if (event.key === "r") document.getElementById("reply-composer")?.focus();
      if (event.key === "n") window.dispatchEvent(new Event("apuris:new-note"));
      if (event.key === "a" && t.assignee?.id !== me.user.id) {
        document.getElementById("assign-to-me")?.click();
      }
      if (event.key === "e") document.getElementById("closure-code")?.focus();
      if (event.key === "j" || event.key === "k") {
        const ids = JSON.parse(sessionStorage.getItem("apuris.queue.ticketIds") ?? "[]") as string[];
        const current = ids.indexOf(t.id);
        const next = current + (event.key === "j" ? 1 : -1);
        if (current >= 0 && ids[next]) navigate(`/tickets/${ids[next]}`);
      }
      if (event.key === "?") {
        window.alert(
          "Shortcuts: j/k next/previous · r reply · n note · a assign to me · e resolve · ? help",
        );
      }
    };
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, [me.user.id, navigate, t.assignee?.id, t.id]);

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
      {live.collaborators.length > 0 && (
        <p className={styles.presence} role="status">
          {live.collaborators.map((person) => person.user_name).join(", ")}{" "}
          {live.collaborators.some((person) => person.typing) ? "is typing" : "is viewing"}.
        </p>
      )}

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
            {canWrite && t.status !== "closed" && (
              <ReplyForm ticket={t} macros={macros.data ?? []} setTyping={live.setTyping} />
            )}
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
            <p>Tier: {t.customer?.tier ?? "Standard"}</p>
            <p>CSAT: {t.csat_response ? `${t.csat_response.score}/5` : "No response"}</p>
          </Card>
          <Card>
            <h2 className={styles.cardTitle}>Work it</h2>
            {canWrite ? (
              <div className={styles.controls}>
                <div className={styles.buttons}>
                  {t.allowed_transitions
                    .filter((to) => to !== "resolved")
                    .map((to) => (
                      <Button key={to} size="sm" variant="secondary" onClick={() => move(to)}>
                        {to === "in_progress" && t.status === "resolved"
                          ? "Reopen"
                          : `Move to ${STATUS_LABELS[to]}`}
                      </Button>
                    ))}
                </div>
                {t.allowed_transitions.includes("resolved") && (
                  <div className={styles.controls}>
                    <Select
                      id="closure-code"
                      label="Closure code"
                      placeholder="Choose"
                      options={(closureCodes.data ?? []).map((code) => ({
                        value: code.id,
                        label: code.name,
                      }))}
                      value={closureCode}
                      onChange={(event) => setClosureCode(event.target.value)}
                    />
                    <Textarea
                      label="Resolution note"
                      rows={2}
                      value={resolutionNote}
                      onChange={(event) => setResolutionNote(event.target.value)}
                    />
                    <Button size="sm" disabled={!closureCode} onClick={() => move("resolved")}>
                      Resolve ticket
                    </Button>
                  </div>
                )}
                <Select
                  label="Assignee"
                  placeholder="Unassigned"
                  options={(members.data ?? [])
                    .filter((m) => m.is_active)
                    .map((m) => ({ value: m.id, label: m.full_name }))}
                  value={t.assignee?.id ?? ""}
                  onChange={(e) => assign(e.target.value || null)}
                />
                {t.routed_by === "model_low_confidence" && predictedDepartment && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() =>
                      save.mutate(async () =>
                        unwrap(
                          await api.POST("/api/v1/tickets/{ticket_id}/routing-review", {
                            ...path,
                            body: {
                              accept: false,
                              department_id: predictedDepartment.id,
                              reason: "Agent accepted the predicted team from triage",
                            },
                          }),
                        ),
                      )
                    }
                  >
                    Assign to {predictedDepartment.name}
                  </Button>
                )}
                {t.routed_by.startsWith("model") &&
                  t.predicted_department_id === t.department?.id && (
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() =>
                        save.mutate(async () =>
                          unwrap(
                            await api.POST("/api/v1/tickets/{ticket_id}/routing-review", {
                              ...path,
                              body: { accept: true },
                            }),
                          ),
                        )
                      }
                    >
                      Accept routing
                    </Button>
                  )}
                {t.assignee?.id !== me.user.id && (
                  <Button
                    id="assign-to-me"
                    size="sm"
                    variant="ghost"
                    onClick={() => assign(me.user.id)}
                  >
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
                    {timer.risk_band && (
                      <>
                        {" · "}
                        <Badge
                          tone={
                            timer.risk_band === "high"
                              ? "crit"
                              : timer.risk_band === "medium"
                                ? "warn"
                                : "neutral"
                          }
                        >
                          {timer.risk_band} risk · {Math.round((timer.risk_probability ?? 0) * 100)}
                          %
                        </Badge>
                      </>
                    )}
                  </dd>
                  {(timer.risk_drivers ?? []).length > 0 && (
                    <dd>{(timer.risk_drivers ?? []).map((driver) => driver.label).join(" · ")}</dd>
                  )}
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
          {canWrite && (
            <Card>
              <h2 className={styles.cardTitle}>Related tickets</h2>
              <div className={styles.controls}>
                <Input
                  label="Ticket UUID"
                  value={linkedTicketId}
                  onChange={(event) => setLinkedTicketId(event.target.value)}
                  placeholder="Paste a ticket ID"
                />
                <div className={styles.buttons}>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={!linkedTicketId}
                    onClick={() =>
                      save.mutate(async () =>
                        unwrap(
                          await api.POST("/api/v1/tickets/{ticket_id}/links", {
                            ...path,
                            body: { linked_ticket_id: linkedTicketId, type: "related" },
                          }),
                        ),
                      )
                    }
                  >
                    Link related
                  </Button>
                  <Button
                    size="sm"
                    variant="danger"
                    disabled={!linkedTicketId}
                    onClick={() => {
                      if (window.confirm("Move the duplicate's conversation here and resolve it?"))
                        save.mutate(async () =>
                          unwrap(
                            await api.POST("/api/v1/tickets/{ticket_id}/merge", {
                              ...path,
                              body: { duplicate_ticket_id: linkedTicketId },
                            }),
                          ),
                        );
                    }}
                  >
                    Merge duplicate
                  </Button>
                </div>
              </div>
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}

function ReplyForm({
  ticket,
  macros,
  setTyping,
}: {
  ticket: Ticket;
  macros: Schemas["MacroOut"][];
  setTyping: (active: boolean) => void;
}) {
  const queryClient = useQueryClient();
  const toast = useToast();
  const [body, setBody] = useState("");
  const [internal, setInternal] = useState(false);
  const [macroId, setMacroId] = useState("");
  const [afterReply, setAfterReply] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  useEffect(() => {
    const startNote = () => {
      setInternal(true);
      document.getElementById("reply-composer")?.focus();
    };
    window.addEventListener("apuris:new-note", startNote);
    return () => window.removeEventListener("apuris:new-note", startNote);
  }, []);
  const send = useMutation({
    mutationFn: async () => {
      const attachments = await Promise.all(files.map(uploadAttachment));
      if (macroId) {
        const comment = unwrap(
          await api.POST("/api/v1/tickets/{ticket_id}/macros/{macro_id}/apply", {
            params: { path: { ticket_id: ticket.id, macro_id: macroId } },
            body: { is_internal: internal, expected_revision: ticket.revision },
          }),
        );
        if (attachments.length) {
          await api.POST("/api/v1/tickets/{ticket_id}/attachments", {
            params: { path: { ticket_id: ticket.id } },
            body: { attachments },
          });
        }
        return comment;
      }
      const comment = unwrap(
        await api.POST("/api/v1/tickets/{ticket_id}/comments", {
          params: { path: { ticket_id: ticket.id } },
          body: {
            body_md: body.trim(),
            is_internal: internal,
            expected_revision: ticket.revision,
            attachments,
          },
        }),
      );
      if (afterReply) {
        await api.POST("/api/v1/tickets/{ticket_id}/transition", {
          params: { path: { ticket_id: ticket.id } },
          body: { to: afterReply as Status },
        });
      }
      return comment;
    },
    onSuccess: () => {
      setBody("");
      setMacroId("");
      setFiles([]);
      setTyping(false);
      void queryClient.invalidateQueries({ queryKey: ["tickets"] });
    },
    onError: (e) => toast.push({ tone: "crit", title: e instanceof Error ? e.message : "Failed" }),
  });
  const onSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (body.trim() || macroId) send.mutate();
  };
  return (
    <form className={styles.reply} onSubmit={onSubmit}>
      <Textarea
        id="reply-composer"
        label={internal ? "Internal note" : "Reply to customer"}
        rows={4}
        value={body}
        onFocus={() => setTyping(true)}
        onBlur={() => setTyping(false)}
        onChange={(e) => {
          setBody(e.target.value);
          setTyping(Boolean(e.target.value));
        }}
      />
      <Select
        label="Macro"
        placeholder="No macro"
        options={macros.map((macro) => ({ value: macro.id, label: macro.title }))}
        value={macroId}
        onChange={async (event) => {
          const id = event.target.value;
          setMacroId(id);
          if (!id) return;
          const preview = unwrap(
            await api.GET("/api/v1/tickets/{ticket_id}/macros/{macro_id}/preview", {
              params: { path: { ticket_id: ticket.id, macro_id: id } },
            }),
          );
          setBody(preview.body_md);
        }}
      />
      <Checkbox
        label="Internal note (the customer won't see it)"
        checked={internal}
        onChange={(e) => setInternal(e.target.checked)}
      />
      <Input
        label="Attachments"
        type="file"
        multiple
        accept=".png,.jpg,.jpeg,.gif,.webp,.pdf"
        onChange={(event) => setFiles(Array.from(event.target.files ?? []).slice(0, 5))}
        hint={files.length ? `${files.length} file(s) selected` : "Up to 5 images or PDFs."}
      />
      {!internal && (
        <Select
          label="After sending"
          placeholder="Keep current status"
          options={ticket.allowed_transitions
            .filter((status) => status !== "resolved")
            .map((status) => ({ value: status, label: `Set ${STATUS_LABELS[status]}` }))}
          value={afterReply}
          onChange={(event) => setAfterReply(event.target.value)}
        />
      )}
      <div>
        <Button type="submit" loading={send.isPending}>
          {internal ? "Add note" : "Send reply"}
        </Button>
      </div>
    </form>
  );
}
