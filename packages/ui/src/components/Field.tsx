import { useId, type ReactNode } from "react";

import styles from "./Field.module.css";

export interface FieldOwnProps {
  /** Visible label. Every control has one; hide it visually with hideLabel if needed. */
  label: ReactNode;
  hint?: ReactNode;
  error?: ReactNode;
  hideLabel?: boolean;
}

export interface FieldIds {
  inputId: string;
  describedBy: string | undefined;
  invalid: boolean;
}

/** Shared label / hint / error layout and the ARIA wiring between them. */
export function Field({
  id,
  label,
  hint,
  error,
  hideLabel,
  required,
  children,
}: FieldOwnProps & {
  id?: string;
  required?: boolean;
  children: (ids: FieldIds) => ReactNode;
}) {
  const generated = useId();
  const inputId = id ?? `f${generated}`;
  const hintId = hint ? `${inputId}-hint` : undefined;
  const errorId = error ? `${inputId}-error` : undefined;
  const describedBy = [hintId, errorId].filter(Boolean).join(" ") || undefined;

  return (
    <div className={styles.field}>
      <label htmlFor={inputId} className={hideLabel ? "apuris-visually-hidden" : styles.label}>
        {label}
        {required && (
          <span className={styles.required} aria-hidden="true">
            *
          </span>
        )}
      </label>
      {children({ inputId, describedBy, invalid: Boolean(error) })}
      {hint && (
        <span id={hintId} className={styles.hint}>
          {hint}
        </span>
      )}
      {error && (
        <span id={errorId} className={styles.error} role="alert">
          {error}
        </span>
      )}
    </div>
  );
}

export { styles as fieldStyles };
