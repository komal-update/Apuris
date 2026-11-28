import { Card, EmptyState } from "@relay/ui";

import styles from "./Page.module.css";

export function OnboardingPage() {
  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <h1>Onboarding</h1>
      </header>
      <Card>
        <EmptyState title="The onboarding wizard arrives in milestone M3" />
      </Card>
    </div>
  );
}
