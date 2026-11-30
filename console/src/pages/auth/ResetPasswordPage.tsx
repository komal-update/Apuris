import { zodResolver } from "@hookform/resolvers/zod";
import { unwrap } from "@apuris/api-client";
import { Button, Input } from "@apuris/ui";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link, useSearchParams } from "react-router-dom";
import { z } from "zod";

import { api } from "../../api";
import { applyApiError } from "../../lib/forms";
import { passwordSchema } from "../../lib/validation";
import styles from "./Auth.module.css";
import { AuthLayout, FormError } from "./AuthLayout";

const schema = z
  .object({ password: passwordSchema, confirm: z.string() })
  .refine((v) => v.password === v.confirm, {
    path: ["confirm"],
    message: "The passwords don't match.",
  });
type Values = z.infer<typeof schema>;

export function ResetPasswordPage() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [done, setDone] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { password: "", confirm: "" },
  });

  const onSubmit = handleSubmit(async ({ password }) => {
    setFormError(null);
    try {
      unwrap(await api.POST("/api/v1/auth/password/reset", { body: { token, password } }));
      setDone(true);
    } catch (error) {
      setFormError(applyApiError(error, setError, ["password"]));
    }
  });

  return (
    <AuthLayout title="Choose a new password" footer={<Link to="/login">Back to sign in</Link>}>
      {done ? (
        <p className={styles.notice} role="status">
          Your password has been changed and you've been signed out everywhere.{" "}
          <Link to="/login">Sign in with your new password</Link>.
        </p>
      ) : !token ? (
        <FormError message="This reset link is incomplete. Use the link from the email, or request a new one." />
      ) : (
        <form className={styles.form} onSubmit={onSubmit} noValidate>
          <FormError message={formError} />
          <Input
            label="New password"
            type="password"
            autoComplete="new-password"
            hint="At least 8 characters, with a letter and a digit."
            error={errors.password?.message}
            {...register("password")}
          />
          <Input
            label="Confirm new password"
            type="password"
            autoComplete="new-password"
            error={errors.confirm?.message}
            {...register("confirm")}
          />
          <Button type="submit" loading={isSubmitting} fullWidth>
            Change password
          </Button>
        </form>
      )}
    </AuthLayout>
  );
}
