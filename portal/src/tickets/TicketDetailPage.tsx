import { Badge, Button, Markdown, Textarea } from "@apuris/ui";
import { useEffect, useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";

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
  streamTicketEvents,
  useSubmitCsat,
} from "./data";
import styles from "./Tickets.module.css";

export function TicketDetailPage() {
  const { ticketId = "" } = useParams();
  const ticket = useMyTicket(ticketId);
  const reply = useReply(ticketId);
  const transition = useTransition(ticketId);
  const queryClient = useQueryClient();
  const [body, setBody] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [reopenReason, setReopenReason] = useState("");
  const [rating, setRating] = useState<number | null>(null);
  const [ratingComment, setRatingComment] = useState("");
  const csat = useSubmitCsat(ticketId);
  useEffect(() => {
    const controller = new AbortController();
    void streamTicketEvents(
      ticketId,
      () => {
        void queryClient.invalidateQueries({ queryKey: ["my-tickets", ticketId] });
      },
      controller.signal,
    ).catch(() => undefined);
    return () => controller.abort();
  }, [ticketId, queryClient]);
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

  const stages = ["Submitted", "With team", "In progress", "Resolved"];
  const stage =
    t.status === "submitted"
      ? 0
      : t.status === "with_team"
        ? 1
        : t.status === "in_progress" || t.status === "waiting_on_customer"
          ? 2
          : 3;
  const firstTimer = t.sla_timers.find((timer) => timer.kind === "first_response");
  const firstReply = t.first_responded_at
    ? `Replied in ${Math.max(0, (new Date(t.first_responded_at).getTime() - new Date(t.created_at).getTime()) / 3_600_000).toFixed(1)} h · ${firstTimer?.met_at && new Date(firstTimer.met_at) <= new Date(firstTimer.due_at) ? "on time" : "late"}`
    : firstTimer
      ? `First reply due ${new Date(firstTimer.due_at).toLocaleString()}`
      : "No reply target set";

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
          {t.assignee && <span className={help.muted}> · {t.assignee.name}</span>}
        </p>
      </header>

      <section aria-label="Ticket progress">
        <ol className={styles.stepper}>
          {stages.map((label, index) => (
            <li
              key={label}
              className={styles.step}
              data-active={index <= stage}
              aria-current={index === stage ? "step" : undefined}
            >
              {label}
            </li>
          ))}
        </ol>
        <p className={help.muted}>{firstReply}</p>
      </section>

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
            <Button
              variant="secondary"
              onClick={() => {
                if (t.status === "resolved" && !reopenReason.trim())
                  return setError("Add a reason before reopening.");
                transition.mutate({
                  to: "in_progress",
                  ...(t.status === "resolved" ? { reason: reopenReason.trim() } : {}),
                });
              }}
            >
              It&apos;s not fixed: reopen
            </Button>
          )}
          {t.allowed_transitions.includes("resolved") && (
            <Button variant="secondary" onClick={() => transition.mutate({ to: "resolved" })}>
              Mark as solved
            </Button>
          )}
          {t.allowed_transitions.includes("closed") && (
            <Button variant="secondary" onClick={() => transition.mutate({ to: "closed" })}>
              Close ticket
            </Button>
          )}
        </div>
      )}

      {t.status === "resolved" && t.allowed_transitions.includes("in_progress") && (
        <Textarea
          label="Reason for reopening"
          rows={2}
          value={reopenReason}
          onChange={(e) => setReopenReason(e.target.value)}
        />
      )}

      {t.status === "resolved" && (
        <form
          className={styles.form}
          onSubmit={async (event) => {
            event.preventDefault();
            if (rating === null) return setError("Choose a rating from 1 to 5.");
            try {
              await csat.mutateAsync({ score: rating, comment: ratingComment.trim() || undefined });
              setError(null);
            } catch (cause) {
              setError(cause instanceof Error ? cause.message : "We couldn't save your rating.");
            }
          }}
        >
          <fieldset className={styles.rating}>
            <legend>
              {t.csat_response ? "Update your rating" : "How was your support experience?"}
            </legend>
            {[1, 2, 3, 4, 5].map((value) => (
              <label key={value}>
                <input
                  type="radio"
                  name="ticket-rating"
                  value={value}
                  checked={
                    rating === value || (rating === null && t.csat_response?.score === value)
                  }
                  onChange={() => setRating(value)}
                />
                {value}
              </label>
            ))}
          </fieldset>
          <Textarea
            label="Comment (optional)"
            rows={2}
            value={ratingComment}
            onChange={(e) => setRatingComment(e.target.value)}
          />
          {t.csat_response && (
            <p className={help.muted}>Your current rating is {t.csat_response.score}/5.</p>
          )}
          <Button type="submit" variant="brand" loading={csat.isPending}>
            {t.csat_response ? "Update rating" : "Send rating"}
          </Button>
        </form>
      )}

      {t.events.length > 0 && (
        <section aria-labelledby="timeline-title">
          <h2 id="timeline-title" className={help.sectionTitle}>
            Updates
          </h2>
          <ol className={styles.timeline}>
            {t.events.map((event) => (
              <li key={event.id}>
                {event.type === "status"
                  ? `Status: ${STATUS_LABELS[event.to_value ?? ""] ?? event.to_value}`
                  : event.type === "created"
                    ? "Request submitted"
                    : event.type === "comment"
                      ? "A reply was added"
                      : "An attachment was added"}{" "}
                · {formatDate(event.at)}
              </li>
            ))}
          </ol>
        </section>
      )}

      {(t.chat_transcript?.length ?? 0) > 0 && (
        <details>
          <summary>Original chat transcript</summary>
          <div className={styles.conversation}>
            {(t.chat_transcript ?? []).map((message, index) => (
              <div
                key={`${message.at}-${index}`}
                className={message.sender === "customer" ? styles.message : styles.messageTeam}
              >
                <p className={styles.messageMeta}>
                  {message.sender === "customer" ? "You" : "Assistant"} · {formatDate(message.at)}
                </p>
                <p className={styles.pre}>{message.content}</p>
              </div>
            ))}
          </div>
        </details>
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
