import { zodResolver } from "@hookform/resolvers/zod";
import { unwrap } from "@apuris/api-client";
import { Button, Input } from "@apuris/ui";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link } from "react-router-dom";
import { z } from "zod";

import { api } from "../../api";
import { useAuth } from "../../auth/useAuth";
import { applyApiError, rememberedWorkspace } from "../../lib/forms";
import styles from "./Auth.module.css";
import { AuthLayout, FormError } from "./AuthLayout";

const schema = z.object({
  workspace: z.string().trim().min(1, "Enter your workspace name."),
  email: z.string().trim().email("Enter a valid email address."),
  password: z.string().min(1, "Enter your password."),
});
type Values = z.infer<typeof schema>;

export function LoginPage() {
  const { signIn } = useAuth();
  const [formError, setFormError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { workspace: rememberedWorkspace(), email: "", password: "" },
  });

  const onSubmit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      signIn(unwrap(await api.POST("/api/v1/auth/login", { body: values })));
    } catch (error) {
      setFormError(applyApiError(error, setError, ["workspace", "email", "password"]));
    }
  });

  return (
    <AuthLayout
      title="Sign in to Apuris"
      footer={
        <>
          New to Apuris? <Link to="/signup">Create a workspace</Link>
        </>
      }
    >
      <form className={styles.form} onSubmit={onSubmit} noValidate>
        <FormError message={formError} />
        <Input
          label="Workspace"
          hint="The name your company signed up with, e.g. tunewave."
          autoComplete="organization"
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
        <Input
          label="Password"
          type="password"
          autoComplete="current-password"
          error={errors.password?.message}
          {...register("password")}
        />
        <Button type="submit" loading={isSubmitting} fullWidth>
          Sign in
        </Button>
        <Link to="/forgot-password">Forgot your password?</Link>
      </form>
    </AuthLayout>
  );
}
