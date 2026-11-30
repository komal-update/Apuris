import { useId, useState, type DragEvent, type ReactNode } from "react";

import { cx } from "./cx";
import styles from "./FileDropzone.module.css";

export interface FileDropzoneProps {
  label: string;
  hint?: ReactNode;
  /** Comma-separated extensions, e.g. ".csv,.xlsx". */
  accept?: string;
  maxSizeBytes?: number;
  disabled?: boolean;
  error?: ReactNode;
  onFileSelected: (file: File) => void;
}

function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${Math.round(bytes / (1024 * 1024))} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}

export function validateFile(file: File, accept?: string, maxSizeBytes?: number): string | null {
  if (accept) {
    const allowed = accept.split(",").map((ext) => ext.trim().toLowerCase());
    const name = file.name.toLowerCase();
    if (!allowed.some((ext) => name.endsWith(ext))) {
      return `This file type isn't supported. Use ${allowed.join(" or ")}.`;
    }
  }
  if (maxSizeBytes !== undefined && file.size > maxSizeBytes) {
    return `This file is larger than ${formatBytes(maxSizeBytes)}.`;
  }
  return null;
}

/**
 * Drag-and-drop file picker built on a real <input type="file">, so it is keyboard
 * operable (Tab to focus, Enter/Space to open the picker) and announced by screen readers.
 */
export function FileDropzone({
  label,
  hint,
  accept,
  maxSizeBytes,
  disabled = false,
  error,
  onFileSelected,
}: FileDropzoneProps) {
  const id = useId();
  const [dragging, setDragging] = useState(false);
  const [localError, setLocalError] = useState<string | null>(null);
  const shownError = error ?? localError;
  const hintId = `${id}-hint`;
  const errorId = `${id}-error`;

  function handle(file: File | undefined) {
    if (!file || disabled) return;
    const problem = validateFile(file, accept, maxSizeBytes);
    setLocalError(problem);
    if (!problem) onFileSelected(file);
  }

  function onDrop(event: DragEvent<HTMLLabelElement>) {
    event.preventDefault();
    setDragging(false);
    handle(event.dataTransfer.files[0]);
  }

  return (
    <div>
      {/* Drag-and-drop is a pointer-only enhancement; keyboard users reach the native
          file input inside this label, which opens the system picker. */}
      {/* eslint-disable-next-line jsx-a11y/no-noninteractive-element-interactions */}
      <label
        htmlFor={id}
        className={cx(
          styles.zone,
          dragging && styles.dragging,
          disabled && styles.disabled,
          Boolean(shownError) && styles.invalid,
        )}
        onDragOver={(event) => {
          event.preventDefault();
          if (!disabled) setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
      >
        <span className={styles.title}>{label}</span>
        <span className={styles.hint} id={hintId}>
          Drag a file here or <span className={styles.browse}>browse</span>
          {hint ? <> · {hint}</> : null}
        </span>
        <input
          id={id}
          type="file"
          className="apuris-visually-hidden"
          accept={accept}
          disabled={disabled}
          aria-describedby={shownError ? `${hintId} ${errorId}` : hintId}
          aria-invalid={shownError ? true : undefined}
          onChange={(event) => {
            handle(event.target.files?.[0]);
            event.target.value = "";
          }}
        />
      </label>
      {shownError && (
        <p id={errorId} className={styles.error} role="alert">
          {shownError}
        </p>
      )}
    </div>
  );
}
