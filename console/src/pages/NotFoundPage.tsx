import { EmptyState } from "@apuris/ui";
import { Link } from "react-router-dom";

import styles from "./Page.module.css";

export function NotFoundPage() {
  return (
    <main className={styles.centered}>
      <EmptyState
        title="Page not found"
        description="The page you're looking for doesn't exist or has moved."
        action={<Link to="/">Go to the start page</Link>}
      />
    </main>
  );
}
