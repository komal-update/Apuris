import { forwardRef, type TextareaHTMLAttributes } from "react";

import { cx } from "./cx";
import { Field, fieldStyles, type FieldOwnProps } from "./Field";

export interface TextareaProps
  extends Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, "children">, FieldOwnProps {}

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(function Textarea(
  { label, hint, error, hideLabel, id, required, className, ...rest },
  ref,
) {
  return (
    <Field
      id={id}
      label={label}
      hint={hint}
      error={error}
      hideLabel={hideLabel}
      required={required}
    >
      {({ inputId, describedBy, invalid }) => (
        <textarea
          ref={ref}
          id={inputId}
          required={required}
          aria-invalid={invalid || undefined}
          aria-describedby={describedBy}
          className={cx(fieldStyles.control, fieldStyles.textarea, className)}
          {...rest}
        />
      )}
    </Field>
  );
});
