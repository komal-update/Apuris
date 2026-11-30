import { zodResolver } from "@hookform/resolvers/zod";
import { unwrap } from "@apuris/api-client";
import { Button, Input } from "@apuris/ui";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link } from "react-router-dom";
import { z } from "zod";

import { api } from "../../api";
import { applyApiError, rememberedWorkspace } from "../../lib/forms";
import styles from "./Auth.module.css";
import { AuthLayout, FormError } from "./AuthLayout";

const schema = z.object({
  workspace: z.string().trim().min(1, "Enter your workspace name."),
  email: z.string().trim().email("Enter a valid email address."),
});
type Values = z.infer<typeof schema>;

export function ForgotPasswordPage() {
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { workspace: rememberedWorkspace(), email: "" },
  });

  const onSubmit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      unwrap(await api.POST("/api/v1/auth/password/forgot", { body: values }));
      setSentTo(values.email);
    } catch (error) {
      setFormError(applyApiError(error, setError, ["workspace", "email"]));
    }
  });

  return (
    <AuthLayout
      title="Reset your password"
      description="We'll email you a link to choose a new password."
      footer={<Link to="/login">Back to sign in</Link>}
    >
      {sentTo ? (
        <p className={styles.notice} role="status">
          If an account exists for {sentTo}, a reset link is on its way. It expires in an hour.
        </p>
      ) : (
        <form className={styles.form} onSubmit={onSubmit} noValidate>
          <FormError message={formError} />
          <Input
            label="Workspace"
            autoCapitalize="none"
            error={errors.workspace?.message}
            {...register("workspace")}
          />
          <Input
            label="Work email"
            type="email"
            autoComplete="email"
            error={errors.email?.message}
            {...register("email")}
          />
          <Button type="submit" loading={isSubmitting} fullWidth>
            Email me a reset link
          </Button>
        </form>
      )}
    </AuthLayout>
  );
}
