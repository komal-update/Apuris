import { zodResolver } from "@hookform/resolvers/zod";
import { ApiError, unwrap } from "@apuris/api-client";
import { Button, Input } from "@apuris/ui";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { api } from "../api";
import type { Branding } from "../auth/context";
import { usePortalAuth } from "../auth/usePortalAuth";
import styles from "./Page.module.css";

type Mode = "password" | "code";

const passwordSchema = z.object({
  email: z.string().trim().email("Enter a valid email address."),
  password: z.string().min(1, "Enter your password."),
});
const emailSchema = z.object({ email: z.string().trim().email("Enter a valid email address.") });
const codeSchema = z.object({
  code: z.string().regex(/^\d{6}$/, "Enter the 6-digit code from the email."),
});

function message(error: unknown) {
  return error instanceof ApiError ? error.message : "Something went wrong. Try again.";
}

export function LoginPage({ branding }: { branding: Branding }) {
  const [mode, setMode] = useState<Mode>("password");
  return (
    <div className={styles.card}>
      <h1 className={styles.title}>Sign in to {branding.name} help centre</h1>
      <div className={styles.tabs} role="group" aria-label="Sign-in method">
        <button
          type="button"
          className={styles.tab}
          aria-pressed={mode === "password"}
          onClick={() => setMode("password")}
        >
          Password
        </button>
        <button
          type="button"
          className={styles.tab}
          aria-pressed={mode === "code"}
          onClick={() => setMode("code")}
        >
          Email me a code
        </button>
      </div>
      {mode === "password" ? (
        <PasswordForm workspace={branding.slug} />
      ) : (
        <CodeForm workspace={branding.slug} />
      )}
    </div>
  );
}

function PasswordForm({ workspace }: { workspace: string }) {
  const { signIn } = usePortalAuth();
  const [error, setError] = useState<string | null>(null);
  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<z.infer<typeof passwordSchema>>({
    resolver: zodResolver(passwordSchema),
    defaultValues: { email: "", password: "" },
  });
  const onSubmit = handleSubmit(async (values) => {
    setError(null);
    try {
      signIn(
        unwrap(await api.POST("/api/v1/portal/auth/login", { body: { workspace, ...values } })),
      );
    } catch (e) {
      setError(message(e));
    }
  });
  return (
    <form className={styles.form} onSubmit={onSubmit} noValidate>
      {error && (
        <p className={styles.error} role="alert">
          {error}
        </p>
      )}
      <Input
        label="Email"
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
      <Button type="submit" variant="brand" loading={isSubmitting} fullWidth>
        Sign in
      </Button>
    </form>
  );
}

function CodeForm({ workspace }: { workspace: string }) {
  const { signIn } = usePortalAuth();
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const emailForm = useForm<z.infer<typeof emailSchema>>({
    resolver: zodResolver(emailSchema),
    defaultValues: { email: "" },
  });
  const codeForm = useForm<z.infer<typeof codeSchema>>({
    resolver: zodResolver(codeSchema),
    defaultValues: { code: "" },
  });

  const requestCode = emailForm.handleSubmit(async ({ email }) => {
    setError(null);
    try {
      unwrap(await api.POST("/api/v1/portal/auth/otp/request", { body: { workspace, email } }));
      setSentTo(email);
    } catch (e) {
      setError(message(e));
    }
  });
  const verify = codeForm.handleSubmit(async ({ code }) => {
    setError(null);
    try {
      signIn(
        unwrap(
          await api.POST("/api/v1/portal/auth/otp/verify", {
            body: { workspace, email: sentTo ?? "", code },
          }),
        ),
      );
    } catch (e) {
      setError(message(e));
    }
  });

  const errorBox = error && (
    <p className={styles.error} role="alert">
      {error}
    </p>
  );

  if (!sentTo) {
    return (
      <form className={styles.form} onSubmit={requestCode} noValidate>
        {errorBox}
        <Input
          label="Email"
          type="email"
          autoComplete="email"
          hint="We'll email you a 6-digit code. No password needed."
          error={emailForm.formState.errors.email?.message}
          {...emailForm.register("email")}
        />
        <Button type="submit" variant="brand" loading={emailForm.formState.isSubmitting} fullWidth>
          Email me a code
        </Button>
      </form>
    );
  }
  return (
    <form className={styles.form} onSubmit={verify} noValidate>
      <p className={styles.notice} role="status">
        If {sentTo} has an account, a code is on its way. It expires in 10 minutes.
      </p>
      {errorBox}
      <Input
        label="6-digit code"
        inputMode="numeric"
        autoComplete="one-time-code"
        maxLength={6}
        error={codeForm.formState.errors.code?.message}
        {...codeForm.register("code")}
      />
      <Button type="submit" variant="brand" loading={codeForm.formState.isSubmitting} fullWidth>
        Sign in
      </Button>
      <Button variant="ghost" onClick={() => setSentTo(null)}>
        Use a different email
      </Button>
    </form>
  );
}
