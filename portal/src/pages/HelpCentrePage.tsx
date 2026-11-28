import { Button, EmptyState } from "@relay/ui";

import type { Branding, Customer } from "../auth/context";
import { usePortalAuth } from "../auth/usePortalAuth";
import styles from "./Page.module.css";

export function HelpCentrePage({ branding, customer }: { branding: Branding; customer: Customer }) {
  const { signOut } = usePortalAuth();
  return (
    <div className={styles.card}>
      <EmptyState
        headingLevel={2}
        icon="✦"
        title="Help centre coming soon"
        description={`${branding.name} is setting up answers to common questions. You're signed in as ${customer.email}.`}
        action={
          <Button variant="secondary" onClick={() => void signOut()}>
            Sign out
          </Button>
        }
      />
    </div>
  );
}
