import { unwrap } from "@relay/api-client";
import { Badge, Card } from "@relay/ui";
import { useQuery } from "@tanstack/react-query";

import { api } from "../api";
import styles from "./Page.module.css";

function useApiStatus() {
  return useQuery({
    queryKey: ["healthz"],
    queryFn: async () => unwrap(await api.GET("/healthz")),
  });
}

export function HomePage() {
  const status = useApiStatus();
  return (
    <main className={styles.centered}>
      <Card className={styles.panel} title="Relay Console" headingLevel={1}>
        <p className={styles.muted}>Sign-up and log-in screens arrive with milestone M2.</p>
        <div className={styles.row}>
          <span>API</span>
          {status.isPending ? (
            <Badge>Checking…</Badge>
          ) : status.isSuccess ? (
            <Badge tone="good">Reachable</Badge>
          ) : (
            <Badge tone="crit">Unreachable</Badge>
          )}
        </div>
      </Card>
    </main>
  );
}
