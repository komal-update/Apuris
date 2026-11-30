import { unwrap } from "@apuris/api-client";
import { Button, Checkbox, Input, Select, Textarea } from "@apuris/ui";
import { useMemo, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { api } from "../api";
import { usePortalAuth } from "../auth/usePortalAuth";
import { Breadcrumbs } from "../help/Breadcrumbs";
import { useDocumentMeta, useHelpTree, useIssue } from "../help/data";
import help from "../help/Help.module.css";
import { ACCEPT, fileError, formatDate, MAX_FILES, uploadAttachment, type Ticket } from "./data";
import styles from "./Tickets.module.css";

/** /tickets/new?issue=<slug>&tried=1,2 — the issue page's "Still need help" lands here. */
export function NewTicketPage() {
  useDocumentMeta("Contact support");
  const [params] = useSearchParams();
  const [created, setCreated] = useState<Ticket | null>(null);
  if (created) return <Confirmation ticket={created} />;
  return (
    <NewTicketForm
      initialIssue={params.get("issue") ?? ""}
      initialTried={(params.get("tried") ?? "").split(",").filter(Boolean).map(Number)}
      onCreated={setCreated}
    />
  );
}

function NewTicketForm({
  initialIssue,
  initialTried,
  onCreated,
}: {
  initialIssue: string;
  initialTried: number[];
  onCreated: (ticket: Ticket) => void;
}) {
  const { state } = usePortalAuth();
  const tree = useHelpTree();
  const [issueSlug, setIssueSlug] = useState(initialIssue);
  const issue = useIssue(issueSlug);
  const [subject, setSubject] = useState<string | null>(null);
  const [description, setDescription] = useState("");
  const [tried, setTried] = useState<number[]>(initialTried);
  const [files, setFiles] = useState<File[]>([]);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [submitting, setSubmitting] = useState(false);

  // Every issue of the published tree, labelled "Category › Issue".
  const options = useMemo(
    () =>
      (tree.data?.categories ?? []).flatMap((c) =>
        c.groups.flatMap((g) =>
          g.issues.map((i) => ({ value: i.slug, label: `${c.title} › ${i.title}`, id: i.id })),
        ),
      ),
    [tree.data],
  );
  const picked = options.find((o) => o.value === issueSlug);
  const steps = picked && issue.data ? issue.data.steps : [];
  // The subject follows the picked issue until the customer types their own.
  const subjectValue = subject ?? issue.data?.title ?? "";

  const onPickIssue = (slug: string) => {
    setIssueSlug(slug);
    setTried([]);
  };

  const onFiles = (list: FileList | null) => {
    const next = [...files, ...Array.from(list ?? [])];
    const problem = next.map(fileError).find(Boolean);
    if (next.length > MAX_FILES) setErrors({ files: `Attach up to ${MAX_FILES} files.` });
    else if (problem) setErrors({ files: problem });
    else {
      setErrors({});
      setFiles(next);
    }
  };

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    const found: Record<string, string> = {};
    if (subjectValue.trim().length < 3) found.subject = "Add a short subject.";
    if (description.trim().length < 15)
      found.description = "Tell us a little more (at least 15 characters).";
    setErrors(found);
    if (Object.keys(found).length) return;
    setSubmitting(true);
    try {
      const attachments = await Promise.all(files.map(uploadAttachment));
      const ticket = unwrap(
        await api.POST("/api/v1/portal/tickets", {
          body: {
            issue_node_id: picked?.id ?? null,
            subject: subjectValue.trim(),
            description: description.trim(),
            steps_tried: steps
              .filter((s) => tried.includes(s.step_no))
              .map((s) => s.instruction_md.slice(0, 200)),
            attachments,
          },
        }),
      );
      onCreated(ticket);
    } catch (error) {
      setErrors({ form: error instanceof Error ? error.message : "Something went wrong." });
    } finally {
      setSubmitting(false);
    }
  };

  const customer = state.status === "signedIn" ? state.customer : null;

  return (
    <div className={help.stack}>
      <Breadcrumbs items={[{ label: "Contact support" }]} />
      <h1 className={help.pageTitle}>Contact support</h1>
      <form className={styles.form} onSubmit={onSubmit} noValidate>
        <Select
          label="What do you need help with?"
          placeholder="Something else"
          options={options}
          value={issueSlug}
          onChange={(e) => onPickIssue(e.target.value)}
        />
        <Input
          label="Subject"
          required
          value={subjectValue}
          maxLength={200}
          onChange={(e) => setSubject(e.target.value)}
          error={errors.subject}
        />
        <Textarea
          label="Describe the problem"
          required
          rows={6}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          hint="What happened, and anything that might help us fix it."
          error={errors.description}
        />
        {steps.length > 0 && (
          <fieldset className={styles.fieldset}>
            <legend>Steps you already tried</legend>
            {steps.map((s) => (
              <Checkbox
                key={s.step_no}
                label={`Step ${s.step_no}: ${(s.instruction_md.split("\n")[0] ?? "").slice(0, 120)}`}
                checked={tried.includes(s.step_no)}
                onChange={(e) =>
                  setTried(
                    e.target.checked ? [...tried, s.step_no] : tried.filter((n) => n !== s.step_no),
                  )
                }
              />
            ))}
          </fieldset>
        )}
        <div className={styles.files}>
          <label htmlFor="ticket-files" className={styles.label}>
            Attachments
          </label>
          <span className={styles.hint} id="ticket-files-hint">
            Up to 5 images or PDFs, 10 MB each.
          </span>
          <input
            id="ticket-files"
            type="file"
            multiple
            accept={ACCEPT}
            aria-describedby="ticket-files-hint"
            onChange={(e) => {
              onFiles(e.target.files);
              e.target.value = "";
            }}
          />
          {files.length > 0 && (
            <ul className={styles.fileList}>
              {files.map((f, i) => (
                <li key={`${f.name}-${i}`}>
                  {f.name}{" "}
                  <Button
                    size="sm"
                    variant="ghost"
                    type="button"
                    aria-label={`Remove ${f.name}`}
                    onClick={() => setFiles(files.filter((_, j) => j !== i))}
                  >
                    Remove
                  </Button>
                </li>
              ))}
            </ul>
          )}
          {errors.files && (
            <p role="alert" className={styles.error}>
              {errors.files}
            </p>
          )}
        </div>
        {customer && (
          <p className={help.muted}>
            We&apos;ll reply to {customer.full_name ? `${customer.full_name}, ` : ""}
            {customer.email}.
          </p>
        )}
        {errors.form && (
          <p role="alert" className={styles.error}>
            {errors.form}
          </p>
        )}
        <div>
          <Button type="submit" variant="brand" loading={submitting}>
            Send to support
          </Button>
        </div>
      </form>
    </div>
  );
}

function Confirmation({ ticket }: { ticket: Ticket }) {
  const due = ticket.sla_timers.find((t) => t.kind === "first_response")?.due_at;
  return (
    <div className={help.stack}>
      <div className={help.success} role="status">
        <h1 className={help.pageTitle}>We&apos;ve got your request</h1>
        <p>
          Your ticket ID is <strong>{ticket.display_id}</strong>.
        </p>
        {ticket.department && <p>It&apos;s with our {ticket.department.name} team.</p>}
        {due && <p>We aim to reply by {formatDate(due)}.</p>}
        <p>We&apos;ve also sent these details to your email.</p>
      </div>
      <p className={styles.actions}>
        <Link to={`/tickets/${ticket.id}`}>View your ticket</Link>
        <Link to="/tickets">All your tickets</Link>
        <Link to="/">Back to help home</Link>
      </p>
    </div>
  );
}
