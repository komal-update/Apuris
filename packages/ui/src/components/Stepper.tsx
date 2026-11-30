import styles from "./Stepper.module.css";
import { cx } from "./cx";

export interface Step {
  id: string;
  label: string;
}

export interface StepperProps {
  steps: Step[];
  current: number;
  completed?: ReadonlySet<string> | string[];
  /** When provided, completed steps and the current step become buttons. */
  onSelect?: (index: number) => void;
  label?: string;
}

export function Stepper({
  steps,
  current,
  completed = [],
  onSelect,
  label = "Progress",
}: StepperProps) {
  const done = completed instanceof Set ? completed : new Set(completed);
  return (
    <nav aria-label={label}>
      <ol className={styles.list}>
        {steps.map((step, index) => {
          const isCurrent = index === current;
          const isComplete = done.has(step.id);
          const navigable = Boolean(onSelect) && (isComplete || isCurrent);
          const status = isComplete ? "completed" : isCurrent ? "current" : "not started";
          const className = cx(
            styles.step,
            isCurrent && styles.current,
            isComplete && !isCurrent && styles.complete,
          );
          const content = (
            <>
              <span className={styles.marker} aria-hidden="true">
                {isComplete && !isCurrent ? "✓" : index + 1}
              </span>
              <span className={styles.label}>{step.label}</span>
              <span className="apuris-visually-hidden">
                , step {index + 1} of {steps.length}, {status}
              </span>
            </>
          );
          return (
            <li key={step.id} className={styles.item}>
              {navigable ? (
                <button
                  type="button"
                  className={className}
                  aria-current={isCurrent ? "step" : undefined}
                  onClick={() => onSelect?.(index)}
                >
                  {content}
                </button>
              ) : (
                <span className={className} aria-current={isCurrent ? "step" : undefined}>
                  {content}
                </span>
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
