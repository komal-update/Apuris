import { Card } from "@relay/ui";

import { tenantSlugFromHost } from "../tenant";
import styles from "./Page.module.css";

export function HomePage() {
  const slug = tenantSlugFromHost(window.location.hostname);
  return (
    <main className={styles.centered}>
      <Card className={styles.panel} title="Help centre" headingLevel={1}>
        {slug ? (
          <p className={styles.muted}>
            Workspace: <strong>{slug}</strong>. Customer sign-in arrives with milestone M2.
          </p>
        ) : (
          <p className={styles.muted}>
            Open your company&apos;s help centre at <code>&lt;company&gt;.localhost:5174</code>.
          </p>
        )}
      </Card>
    </main>
  );
}
