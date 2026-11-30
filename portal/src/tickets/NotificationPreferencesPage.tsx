import { Button } from "@apuris/ui";
import { useEffect, useState } from "react";

import { Breadcrumbs } from "../help/Breadcrumbs";
import { useDocumentMeta } from "../help/data";
import help from "../help/Help.module.css";
import { useNotificationPreferences } from "./data";
import styles from "./Tickets.module.css";

export function NotificationPreferencesPage() {
  useDocumentMeta("Notification preferences");
  const preferences = useNotificationPreferences();
  const [ticketUpdates, setTicketUpdates] = useState(true);
  const [csatRequests, setCsatRequests] = useState(true);
  useEffect(() => {
    if (preferences.data) {
      setTicketUpdates(preferences.data.ticket_updates);
      setCsatRequests(preferences.data.csat_requests);
    }
  }, [preferences.data]);
  return (
    <div className={help.stack}>
      <Breadcrumbs
        items={[{ label: "Your tickets", to: "/tickets" }, { label: "Notifications" }]}
      />
      <h1 className={help.pageTitle}>Notification preferences</h1>
      {preferences.isError && <p role="alert">We couldn't load your preferences.</p>}
      <form
        className={styles.form}
        onSubmit={(event) => {
          event.preventDefault();
          preferences.update.mutate({ ticket_updates: ticketUpdates, csat_requests: csatRequests });
        }}
      >
        <label className={styles.preference}>
          <input
            type="checkbox"
            checked={ticketUpdates}
            onChange={(e) => setTicketUpdates(e.target.checked)}
          />
          Email me about ticket updates and replies
        </label>
        <label className={styles.preference}>
          <input
            type="checkbox"
            checked={csatRequests}
            onChange={(e) => setCsatRequests(e.target.checked)}
          />
          Email me a feedback request after resolution
        </label>
        {preferences.update.isSuccess && <p role="status">Preferences saved.</p>}
        {preferences.update.isError && <p role="alert">We couldn't save your preferences.</p>}
        <Button type="submit" variant="brand" loading={preferences.update.isPending}>
          Save preferences
        </Button>
      </form>
    </div>
  );
}
