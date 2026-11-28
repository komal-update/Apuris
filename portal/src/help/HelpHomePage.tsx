import { Link } from "react-router-dom";

import { usePortalAuth } from "../auth/usePortalAuth";
import { useDocumentMeta, useHelpHome } from "./data";
import styles from "./Help.module.css";
import { SearchBox } from "./SearchBox";
import { useTenant } from "./TenantContext";

export function HelpHomePage() {
  const tenant = useTenant();
  const { state } = usePortalAuth();
  const home = useHelpHome();
  useDocumentMeta(
    undefined,
    `Find answers about ${tenant.name}: search, browse topics or contact support.`,
  );
  const firstName =
    state.status === "signedIn" ? (state.customer.full_name ?? "").trim().split(/\s+/)[0] : "";
  return (
    <div className={styles.stack}>
      <section className={styles.hero} aria-labelledby="greeting">
        <h1 id="greeting" className={styles.heroTitle}>
          {firstName ? `Hi ${firstName}, how can we help?` : "How can we help?"}
        </h1>
        <SearchBox focusOnLoad />
      </section>

      {state.status === "signedIn" && (
        <Link to="/tickets" className={styles.ticketsCard}>
          <span>
            <span className={styles.cardTitle}>Your tickets</span>
            <span className={styles.cardText}>Check progress and reply to our team.</span>
          </span>
          <span aria-hidden="true" className={styles.chevron}>
            ›
          </span>
        </Link>
      )}

      <section aria-labelledby="topics">
        <h2 id="topics" className={styles.sectionTitle}>
          Browse topics
        </h2>
        {home.isPending ? (
          <p role="status">Loading topics…</p>
        ) : home.isError ? (
          <p role="alert">We couldn&apos;t load the topics. Refresh to try again.</p>
        ) : home.data.categories.length === 0 ? (
          <p className={styles.muted}>
            {tenant.name} is still setting up its help centre.{" "}
            <Link to="/tickets/new">Contact support</Link> and we&apos;ll help you directly.
          </p>
        ) : (
          <ul className={styles.topicGrid}>
            {home.data.categories.map((c) => (
              <li key={c.id}>
                <Link to={`/c/${c.slug}`} className={styles.topicCard}>
                  <span className={styles.cardTitle}>{c.title}</span>
                  <span className={styles.cardText}>
                    {c.top_issues.map((i) => i.title).join(" · ")}
                  </span>
                  <span className={styles.cardMeta}>
                    {c.issue_count} {c.issue_count === 1 ? "topic" : "topics"}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
