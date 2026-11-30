import { Badge } from "@apuris/ui";
import { Link } from "react-router-dom";

import { Breadcrumbs } from "../help/Breadcrumbs";
import { useDocumentMeta } from "../help/data";
import help from "../help/Help.module.css";
import { formatDate, STATUS_LABELS, useMyTickets } from "./data";
import styles from "./Tickets.module.css";

export function MyTicketsPage() {
  useDocumentMeta("Your tickets");
  const tickets = useMyTickets();
  return (
    <div className={help.stack}>
      <Breadcrumbs items={[{ label: "Your tickets" }]} />
      <div className={styles.headerRow}>
        <h1 className={help.pageTitle}>Your tickets</h1>
        <Link to="/tickets/new" className={help.contactButton}>
          New request
        </Link>
      </div>
      <Link to="/tickets/notifications">Notification preferences</Link>
      {tickets.isPending && <p role="status">Loading…</p>}
      {tickets.isError && <p role="alert">We couldn&apos;t load your tickets. Try again.</p>}
      {tickets.data && tickets.data.items.length === 0 && (
        <p className={help.muted}>You haven&apos;t raised any tickets yet.</p>
      )}
      {tickets.data && tickets.data.items.length > 0 && (
        <ul className={help.rowList}>
          {tickets.data.items.map((t) => (
            <li key={t.id}>
              <Link to={`/tickets/${t.id}`} className={help.row}>
                <span className={styles.rowMain}>
                  <span>{t.subject}</span>
                  <span className={help.muted}>
                    {t.display_id} · {formatDate(t.created_at)}
                  </span>
                </span>
                <Badge tone={t.status === "waiting_on_customer" ? "warn" : "neutral"}>
                  {STATUS_LABELS[t.status]}
                </Badge>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
