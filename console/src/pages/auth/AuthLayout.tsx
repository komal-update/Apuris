import { Card } from "@apuris/ui";
import type { ReactNode } from "react";

import styles from "./Auth.module.css";

export function AuthLayout({
  title,
  description,
  children,
  footer,
}: {
  title: string;
  description?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
}) {
  return (
    <main className={styles.page}>
      <div className={styles.column}>
        <p className={styles.brand}>
          <span className={styles.mark} aria-hidden="true">
            R
          </span>
          Apuris
        </p>
        <Card title={title} description={description} headingLevel={1}>
          {children}
        </Card>
        {footer && <div className={styles.footer}>{footer}</div>}
      </div>
    </main>
  );
}

export function FormError({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <p className={styles.formError} role="alert">
      {message}
    </p>
  );
}
