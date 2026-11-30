import { zodResolver } from "@hookform/resolvers/zod";
import { unwrap } from "@apuris/api-client";
import { Button, Input } from "@apuris/ui";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link, useSearchParams } from "react-router-dom";
import { z } from "zod";

import { api } from "../../api";
import { useAuth } from "../../auth/useAuth";
import { applyApiError, errorMessage } from "../../lib/forms";
import { passwordSchema } from "../../lib/validation";
import styles from "./Auth.module.css";
import { AuthLayout, FormError } from "./AuthLayout";

const schema = z.object({
  full_name: z.string().trim().min(1, "Enter your name.").max(120),
  password: passwordSchema,
});
type Values = z.infer<typeof schema>;

export function AcceptInvitePage() {
  const { signIn } = useAuth();
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const [formError, setFormError] = useState<string | null>(null);
  const preview = useQuery({
    queryKey: ["invitation", token],
    enabled: token.length > 0,
    retry: false,
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/auth/invitations/{token}", { params: { path: { token } } })),
  });
  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { full_name: "", password: "" },
  });

  const onSubmit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      signIn(
        unwrap(await api.POST("/api/v1/auth/invitations/accept", { body: { token, ...values } })),
      );
    } catch (error) {
      setFormError(applyApiError(error, setError, ["full_name", "password"]));
    }
  });

  if (!token || preview.isError) {
    return (
      <AuthLayout title="Invitation unavailable" footer={<Link to="/login">Go to sign in</Link>}>
        <FormError
          message={token ? errorMessage(preview.error) : "This invitation link is incomplete."}
        />
      </AuthLayout>
    );
  }
  if (preview.isPending) {
    return (
      <AuthLayout title="Join your team">
        <p role="status">Checking your invitation…</p>
      </AuthLayout>
    );
  }

  const invitation = preview.data;
  return (
    <AuthLayout
      title={`Join ${invitation.tenant_name} on Apuris`}
      description={
        <>
          You've been invited as <strong>{invitation.role}</strong>. Your account will use{" "}
          <strong>{invitation.email}</strong> in the <strong>{invitation.workspace}</strong>{" "}
          workspace.
        </>
      }
    >
      <form className={styles.form} onSubmit={onSubmit} noValidate>
        <FormError message={formError} />
        <Input
          label="Your name"
          autoComplete="name"
          error={errors.full_name?.message}
          {...register("full_name")}
        />
        <Input
          label="Choose a password"
          type="password"
          autoComplete="new-password"
          hint="At least 8 characters, with a letter and a digit."
          error={errors.password?.message}
          {...register("password")}
        />
        <Button type="submit" loading={isSubmitting} fullWidth>
          Join workspace
        </Button>
      </form>
    </AuthLayout>
  );
}
