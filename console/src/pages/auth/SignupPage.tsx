import { zodResolver } from "@hookform/resolvers/zod";
import { unwrap } from "@apuris/api-client";
import { Button, Input, Select } from "@apuris/ui";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Link } from "react-router-dom";
import { z } from "zod";

import { api } from "../../api";
import { useAuth } from "../../auth/useAuth";
import { applyApiError } from "../../lib/forms";
import { INDUSTRIES, SIZE_TIERS } from "../../lib/options";
import { passwordSchema } from "../../lib/validation";
import styles from "./Auth.module.css";
import { AuthLayout, FormError } from "./AuthLayout";

const schema = z.object({
  company_name: z.string().trim().min(1, "Enter your company name.").max(120),
  slug: z
    .string()
    .trim()
    .toLowerCase()
    .regex(
      /^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$/,
      "Use lowercase letters, digits and hyphens (up to 40).",
    ),
  industry: z.string().optional(),
  size_tier: z.enum(SIZE_TIERS).optional().or(z.literal("")),
  full_name: z.string().trim().min(1, "Enter your name.").max(120),
  email: z.string().trim().email("Enter a valid email address."),
  password: passwordSchema,
});
type Values = z.infer<typeof schema>;

const FIELDS = [
  "company_name",
  "slug",
  "industry",
  "size_tier",
  "full_name",
  "email",
  "password",
] as const;

function slugify(name: string): string {
  return name
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40);
}

export function SignupPage() {
  const { signIn } = useAuth();
  const [formError, setFormError] = useState<string | null>(null);
  const [slugTouched, setSlugTouched] = useState(false);
  const {
    register,
    handleSubmit,
    setError,
    setValue,
    watch,
    formState: { errors, isSubmitting },
  } = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: {
      company_name: "",
      slug: "",
      industry: "",
      size_tier: "",
      full_name: "",
      email: "",
      password: "",
    },
  });
  const slug = watch("slug");

  const onSubmit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      const body = {
        ...values,
        industry: values.industry || null,
        size_tier: values.size_tier || null,
      };
      signIn(unwrap(await api.POST("/api/v1/auth/signup", { body })));
    } catch (error) {
      const message = applyApiError(error, setError, FIELDS);
      if (message && /workspace name/i.test(message)) setError("slug", { message });
      else setFormError(message);
    }
  });

  const company = register("company_name");

  return (
    <AuthLayout
      title="Create your workspace"
      description="Set up Apuris for your support team. You'll be the workspace owner."
      footer={
        <>
          Already have a workspace? <Link to="/login">Sign in</Link>
        </>
      }
    >
      <form className={styles.form} onSubmit={onSubmit} noValidate>
        <FormError message={formError} />
        <Input
          label="Company name"
          autoComplete="organization"
          error={errors.company_name?.message}
          {...company}
          onChange={(event) => {
            void company.onChange(event);
            if (!slugTouched) setValue("slug", slugify(event.target.value));
          }}
        />
        <Input
          label="Workspace name"
          hint={
            <>
              Your help centre will live at <strong>{slug || "your-company"}.localhost:5174</strong>
            </>
          }
          autoCapitalize="none"
          error={errors.slug?.message}
          {...register("slug", { onChange: () => setSlugTouched(true) })}
        />
        <div className={styles.row}>
          <Select
            label="Industry"
            placeholder="Choose…"
            options={INDUSTRIES}
            {...register("industry")}
          />
          <Select
            label="Company size"
            placeholder="Choose…"
            options={SIZE_TIERS.map((t) => ({ value: t, label: `${t} people` }))}
            {...register("size_tier")}
          />
        </div>
        <Input
          label="Your name"
          autoComplete="name"
          error={errors.full_name?.message}
          {...register("full_name")}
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
          autoComplete="new-password"
          hint="At least 8 characters, with a letter and a digit."
          error={errors.password?.message}
          {...register("password")}
        />
        <Button type="submit" loading={isSubmitting} fullWidth>
          Create workspace
        </Button>
      </form>
    </AuthLayout>
  );
}
