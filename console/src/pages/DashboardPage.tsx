import { Card, EmptyState } from "@relay/ui";
import { Link } from "react-router-dom";

import { useMe } from "../auth/useAuth";
import styles from "./Page.module.css";

export function DashboardPage() {
  const me = useMe();
  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div>
          <h1>Welcome, {me.user.full_name.split(" ")[0]}</h1>
          <p>{me.tenant.name} workspace</p>
        </div>
      </header>
      <Card>
        <EmptyState
          icon="▦"
          title="Your KPI dashboard is coming"
          description="Ticket volume, SLA performance and routing accuracy arrive in a later stage. Start by setting up your workspace."
          action={<Link to="/onboarding">Continue onboarding</Link>}
        />
      </Card>
    </div>
  );
}
