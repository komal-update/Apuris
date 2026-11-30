import { zodResolver } from "@hookform/resolvers/zod";
import { unwrap } from "@apuris/api-client";
import {
  applyTheme,
  Button,
  Card,
  Input,
  Select,
  storedTheme,
  useToast,
  type ThemePreference,
} from "@apuris/ui";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { api } from "../api";
import { useAuth, useCan, useMe } from "../auth/useAuth";
import { applyApiError } from "../lib/forms";
import { INDUSTRIES, SIZE_TIERS } from "../lib/options";
import { FormError } from "./auth/AuthLayout";
import { WidgetSettings } from "./WidgetSettings";
import styles from "./Page.module.css";

const schema = z.object({
  name: z.string().trim().min(1, "Enter a name.").max(120),
  industry: z.string(),
  size_tier: z.string(),
  brand_color: z
    .string()
    .regex(/^#[0-9a-fA-F]{6}$/, "Use a hex colour such as #0f766e.")
    .or(z.literal("")),
  logo_url: z
    .string()
    .trim()
    .url("Enter a full https:// URL.")
    .startsWith("https://", "Use https://.")
    .or(z.literal("")),
});
type Values = z.infer<typeof schema>;

export function SettingsPage() {
  const me = useMe();
  const { reload } = useAuth();
  const canWrite = useCan("tenant:write");
  const canManageWidget = useCan("onboarding:write");
  const toast = useToast();
  const [formError, setFormError] = useState<string | null>(null);
  const [theme, setTheme] = useState<ThemePreference>(storedTheme());
  const t = me.tenant;
  const {
    register,
    handleSubmit,
    setError,
    watch,
    formState: { errors, isSubmitting, isDirty },
    reset,
  } = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: {
      name: t.name,
      industry: t.industry ?? "",
      size_tier: t.size_tier ?? "",
      brand_color: t.brand_color ?? "",
      logo_url: t.logo_url ?? "",
    },
  });
  const brand = watch("brand_color");

  const onSubmit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      const body = {
        name: values.name,
        industry: values.industry || null,
        size_tier: (values.size_tier || null) as (typeof SIZE_TIERS)[number] | null,
        brand_color: values.brand_color || null,
        logo_url: values.logo_url || null,
      };
      unwrap(await api.PATCH("/api/v1/tenant", { body }));
      await reload();
      reset(values);
      toast.push({ title: "Workspace settings saved", tone: "good" });
    } catch (error) {
      setFormError(
        applyApiError(error, setError, [
          "name",
          "industry",
          "size_tier",
          "brand_color",
          "logo_url",
        ]),
      );
    }
  });

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div>
          <h1>Settings</h1>
          <p>Workspace details and how your customer help centre looks.</p>
        </div>
      </header>

      <Card
        title="Workspace"
        description={canWrite ? undefined : "Only owners and admins can change these."}
      >
        <form className={styles.form} onSubmit={onSubmit} noValidate>
          <FormError message={formError} />
          <fieldset
            disabled={!canWrite}
            className={styles.form}
            style={{ border: 0, padding: 0, margin: 0 }}
          >
            <div className={styles.grid2}>
              <Input label="Company name" error={errors.name?.message} {...register("name")} />
              <Input
                label="Workspace name"
                value={t.slug}
                readOnly
                hint="Can't be changed: it's your portal address."
              />
              <Select
                label="Industry"
                placeholder="Not set"
                options={INDUSTRIES}
                {...register("industry")}
              />
              <Select
                label="Company size"
                placeholder="Not set"
                options={SIZE_TIERS.map((s) => ({ value: s, label: `${s} people` }))}
                {...register("size_tier")}
              />
              <Input
                label="Brand colour"
                hint="Used for buttons in your customer help centre."
                placeholder="#0f766e"
                error={errors.brand_color?.message}
                {...register("brand_color")}
              />
              <Input
                label="Logo URL"
                placeholder="https://…"
                error={errors.logo_url?.message}
                {...register("logo_url")}
              />
            </div>
            {/^#[0-9a-fA-F]{6}$/.test(brand) && (
              <div className={styles.row}>
                <span className={styles.muted}>Preview:</span>
                <span
                  aria-hidden="true"
                  style={{
                    width: 24,
                    height: 24,
                    borderRadius: 6,
                    background: brand,
                    display: "inline-block",
                  }}
                />
              </div>
            )}
            {canWrite && (
              <div className={styles.actions}>
                <Button type="submit" loading={isSubmitting} disabled={!isDirty}>
                  Save changes
                </Button>
              </div>
            )}
          </fieldset>
        </form>
      </Card>

      <Card title="Appearance" description="Applies to this browser only.">
        <Select
          label="Theme"
          value={theme}
          onChange={(e) => {
            const value = e.target.value as ThemePreference;
            setTheme(value);
            applyTheme(value);
          }}
          options={[
            { value: "system", label: "Match my device" },
            { value: "light", label: "Light" },
            { value: "dark", label: "Dark" },
          ]}
        />
      </Card>
      {canManageWidget && <WidgetSettings />}
    </div>
  );
}
