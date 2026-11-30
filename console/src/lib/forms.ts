import { ApiError } from "@apuris/api-client";
import type { FieldValues, Path, UseFormSetError } from "react-hook-form";

/**
 * Show an API error on a react-hook-form form. Field-level validation errors go next to
 * their fields; anything else is returned as a form-level message.
 */
export function applyApiError<T extends FieldValues>(
  error: unknown,
  setError: UseFormSetError<T>,
  fields: readonly Path<T>[],
): string | null {
  if (!(error instanceof ApiError))
    return "Something went wrong. Check your connection and try again.";
  const byField = error.fieldErrors();
  let placed = false;
  for (const field of fields) {
    const message = byField[field as string];
    if (message) {
      setError(field, { type: "server", message });
      placed = true;
    }
  }
  return placed ? null : error.message;
}

export function errorMessage(error: unknown): string {
  return error instanceof ApiError || error instanceof Error
    ? error.message
    : "Something went wrong.";
}

const WORKSPACE_KEY = "apuris.workspace";

export function rememberedWorkspace(): string {
  try {
    return localStorage.getItem(WORKSPACE_KEY) ?? "";
  } catch {
    return "";
  }
}

export function rememberWorkspace(slug: string) {
  try {
    localStorage.setItem(WORKSPACE_KEY, slug);
  } catch {
    /* storage unavailable; the field just won't be prefilled next time */
  }
}
