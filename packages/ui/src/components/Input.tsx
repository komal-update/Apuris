import { forwardRef, type InputHTMLAttributes } from "react";

import { cx } from "./cx";
import { Field, fieldStyles, type FieldOwnProps } from "./Field";

export interface InputProps
  extends Omit<InputHTMLAttributes<HTMLInputElement>, "children">, FieldOwnProps {}

export const Input = forwardRef<HTMLInputElement, InputProps>(function Input(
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
        <input
          ref={ref}
          id={inputId}
          required={required}
          aria-invalid={invalid || undefined}
          aria-describedby={describedBy}
          className={cx(fieldStyles.control, className)}
          {...rest}
        />
      )}
    </Field>
  );
});
