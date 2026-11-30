import { Button, Markdown } from "@apuris/ui";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { Breadcrumbs } from "./Breadcrumbs";
import { sendHelpEvent, useDocumentMeta, useIssue } from "./data";
import styles from "./Help.module.css";
import { NotFound } from "./NotFound";
import { useTenant } from "./TenantContext";
import { rememberTried, ticketLink, triedSteps } from "./tried";

export function IssuePage() {
  const { issueSlug = "" } = useParams();
  const tenant = useTenant();
  const issue = useIssue(issueSlug);
  const navigate = useNavigate();
  const [helped, setHelped] = useState<number | null>(null);
  const [tried, setTried] = useState<number[]>(() => triedSteps(issueSlug));
  const stepRefs = useRef<(HTMLLIElement | null)[]>([]);
  useDocumentMeta(issue.data?.title, issue.data?.description || undefined);

  const issueId = issue.data?.id;
  useEffect(() => {
    if (issueId) void sendHelpEvent(tenant.slug, { type: "issue_view", issue_id: issueId });
  }, [issueId, tenant.slug]);

  if (issue.isPending) return <p role="status">Loading…</p>;
  if (issue.isError) return <NotFound />;
  const page = issue.data;
  const steps = page.steps;

  const onHelped = (stepNo: number) => {
    setHelped(stepNo);
    void sendHelpEvent(tenant.slug, { type: "step_helped", issue_id: page.id, step_no: stepNo });
  };
  const onNotHelped = (stepNo: number) => {
    const next = [...new Set([...tried, stepNo])].sort();
    setTried(next);
    rememberTried(issueSlug, next);
    void sendHelpEvent(tenant.slug, {
      type: "step_not_helped",
      issue_id: page.id,
      step_no: stepNo,
    });
    const nextStep = stepRefs.current[stepNo];
    if (nextStep) {
      nextStep.scrollIntoView?.({ behavior: "smooth", block: "center" });
      nextStep.focus();
    } else {
      navigate(ticketLink(issueSlug, next));
    }
  };

  return (
    <article className={styles.stack}>
      <Breadcrumbs
        items={[
          { label: page.category.title, to: `/c/${page.category.slug}` },
          { label: page.title },
        ]}
      />
      <header>
        <p className={styles.eyebrow}>{page.group.title}</p>
        <h1 className={styles.pageTitle}>{page.title}</h1>
        {page.description && <p className={styles.lead}>{page.description}</p>}
      </header>

      {helped !== null ? (
        <div className={styles.success} role="status">
          <strong>Great, glad that sorted it.</strong> Thanks for letting us know.{" "}
          <Link to="/">Back to help home</Link>
        </div>
      ) : (
        <section aria-labelledby="steps-title">
          <h2 id="steps-title" className={styles.sectionTitle}>
            {steps.length > 1 ? "Try these steps" : "What to do"}
          </h2>
          <ol className={styles.steps}>
            {steps.map((step, i) => (
              <li
                key={step.step_no}
                className={styles.stepCard}
                ref={(el) => {
                  stepRefs.current[i] = el;
                }}
                tabIndex={-1}
                aria-labelledby={`step-${step.step_no}-label`}
              >
                <span
                  className={styles.stepNumber}
                  id={`step-${step.step_no}-label`}
                  aria-hidden="true"
                >
                  {step.step_no}
                </span>
                <div className={styles.stepBody}>
                  <span className={styles.visuallyHidden}>Step {step.step_no}</span>
                  <Markdown>{step.instruction_md}</Markdown>
                  {step.article && (
                    <p className={styles.stepArticle}>
                      <Link to={`/a/${step.article.slug}`}>Read: {step.article.title}</Link>
                    </p>
                  )}
                  <div className={styles.stepActions}>
                    <Button size="sm" variant="brand" onClick={() => onHelped(step.step_no)}>
                      This fixed it
                    </Button>
                    <Button
                      size="sm"
                      variant="secondary"
                      onClick={() => onNotHelped(step.step_no)}
                      aria-pressed={tried.includes(step.step_no)}
                    >
                      Still need help
                    </Button>
                  </div>
                </div>
              </li>
            ))}
          </ol>
        </section>
      )}

      <section className={styles.contactBox} aria-labelledby="contact-title">
        <h2 id="contact-title" className={styles.cardTitle}>
          Still stuck?
        </h2>
        <p className={styles.cardText}>
          Our team will pick it up from here. We&apos;ll keep what you already tried.
        </p>
        <Link className={styles.contactButton} to={ticketLink(issueSlug, tried)}>
          Contact support
        </Link>
      </section>

      <Link className={styles.headerLink} to={`/chat?issue=${page.id}`}>
        Chat about this
      </Link>

      {page.related_articles.length > 0 && (
        <section aria-labelledby="related-title">
          <h2 id="related-title" className={styles.sectionTitle}>
            Related articles
          </h2>
          <ul className={styles.rowList}>
            {page.related_articles.map((a) => (
              <li key={a.slug}>
                <Link to={`/a/${a.slug}`} className={styles.row}>
                  <span>{a.title}</span>
                  <span aria-hidden="true" className={styles.chevron}>
                    ›
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
    </article>
  );
}
