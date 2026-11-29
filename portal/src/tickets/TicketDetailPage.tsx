import { Badge, Button, Markdown, Textarea } from "@relay/ui";
import { useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";

import { Breadcrumbs } from "../help/Breadcrumbs";
import { useDocumentMeta } from "../help/data";
import help from "../help/Help.module.css";
import { NotFound } from "../help/NotFound";
import {
  ACCEPT,
  downloadAttachment,
  fileError,
  formatDate,
  MAX_FILES,
  STATUS_LABELS,
  useMyTicket,
  useReply,
  useTransition,
} from "./data";
import styles from "./Tickets.module.css";

export function TicketDetailPage() {
  const { ticketId = "" } = useParams();
  const ticket = useMyTicket(ticketId);
  const reply = useReply(ticketId);
  const transition = useTransition(ticketId);
  const [body, setBody] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [error, setError] = useState<string | null>(null);
  useDocumentMeta(ticket.data ? `${ticket.data.display_id}: ${ticket.data.subject}` : "Ticket");

  if (ticket.isPending) return <p role="status">Loading…</p>;
  if (ticket.isError) return <NotFound />;
  const t = ticket.data;

  const onFiles = (list: FileList | null) => {
    const next = [...files, ...Array.from(list ?? [])];
    const problem = next.length > MAX_FILES ? `Attach up to ${MAX_FILES} files.` : null;
    const fileProblem = problem ?? next.map(fileError).find(Boolean) ?? null;
    setError(fileProblem);
    if (!fileProblem) setFiles(next);
  };

  const onReply = async (event: FormEvent) => {
    event.preventDefault();
    if (!body.trim()) return setError("Write a message first.");
    try {
      await reply.mutateAsync({ body: body.trim(), files });
      setBody("");
      setFiles([]);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "We couldn't send your reply.");
    }
  };

  return (
    <article className={help.stack}>
      <Breadcrumbs items={[{ label: "Your tickets", to: "/tickets" }, { label: t.display_id }]} />
      <header>
        <p className={help.eyebrow}>
          {t.display_id} · opened {formatDate(t.created_at)}
        </p>
        <h1 className={help.pageTitle}>{t.subject}</h1>
        <p>
          <Badge tone={t.status === "waiting_on_customer" ? "warn" : "accent"}>
            {STATUS_LABELS[t.status]}
          </Badge>
          {t.department && <span className={help.muted}> · {t.department.name} team</span>}
        </p>
      </header>

      <section aria-labelledby="conversation-title" className={styles.conversation}>
        <h2 id="conversation-title" className={help.sectionTitle}>
          Conversation
        </h2>
        <div className={styles.message}>
          <p className={styles.messageMeta}>You · {formatDate(t.created_at)}</p>
          <p className={styles.pre}>{t.description}</p>
          {t.steps_tried.length > 0 && (
            <p className={help.muted}>Already tried: {t.steps_tried.join("; ")}</p>
          )}
        </div>
        {t.comments.map((c) => (
          <div
            key={c.id}
            className={c.author_type === "customer" ? styles.message : styles.messageTeam}
          >
            <p className={styles.messageMeta}>
              {c.author_type === "customer" ? "You" : (c.author_name ?? "Support")} ·{" "}
              {formatDate(c.created_at)}
            </p>
            <Markdown>{c.body_md}</Markdown>
          </div>
        ))}
      </section>

      {t.attachments.length > 0 && (
        <section aria-labelledby="files-title">
          <h2 id="files-title" className={help.sectionTitle}>
            Attachments
          </h2>
          <ul className={styles.fileList}>
            {t.attachments.map((a) => (
              <li key={a.id}>
                <Button size="sm" variant="ghost" onClick={() => downloadAttachment(t.id, a.id)}>
                  {a.original_name}
                </Button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {t.allowed_transitions.length > 0 && (
        <div className={styles.actions}>
          {t.allowed_transitions.includes("in_progress") && (
            <Button variant="secondary" onClick={() => transition.mutate("in_progress")}>
              It&apos;s not fixed: reopen
            </Button>
          )}
          {t.allowed_transitions.includes("closed") && (
            <Button variant="secondary" onClick={() => transition.mutate("closed")}>
              Close ticket
            </Button>
          )}
        </div>
      )}

      {t.status !== "closed" && (
        <form className={styles.form} onSubmit={onReply} noValidate>
          <Textarea label="Reply" rows={4} value={body} onChange={(e) => setBody(e.target.value)} />
          <div className={styles.files}>
            <label htmlFor="reply-files" className={styles.label}>
              Attach files
            </label>
            <input
              id="reply-files"
              type="file"
              multiple
              accept={ACCEPT}
              onChange={(e) => {
                onFiles(e.target.files);
                e.target.value = "";
              }}
            />
            {files.length > 0 && (
              <p className={help.muted}>{files.map((f) => f.name).join(", ")}</p>
            )}
          </div>
          {error && (
            <p role="alert" className={styles.error}>
              {error}
            </p>
          )}
          <div>
            <Button type="submit" variant="brand" loading={reply.isPending}>
              Send reply
            </Button>
          </div>
        </form>
      )}
    </article>
  );
}
