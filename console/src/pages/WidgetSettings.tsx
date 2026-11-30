import { unwrap } from "@apuris/api-client";
import { Button, Card, Checkbox, Textarea, useToast } from "@apuris/ui";
import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { api } from "../api";

export function WidgetSettings() {
  const query = useQuery({
    queryKey: ["widget-settings"],
    queryFn: fetchSettings,
    staleTime: Infinity,
  });
  if (query.isPending) return <p role="status">Loading chat settings…</p>;
  if (query.isError) return <p role="alert">We couldn't load chat settings.</p>;
  return <WidgetForm initial={query.data} />;
}

type Settings = Awaited<ReturnType<typeof fetchSettings>>;
async function fetchSettings() {
  return unwrap(await api.GET("/api/v1/chat/widget/settings"));
}

function WidgetForm({ initial }: { initial: Settings }) {
  const toast = useToast();
  const [origins, setOrigins] = useState(initial.allowed_origins.join("\n"));
  const [identity, setIdentity] = useState(initial.identity_public_key ?? "");
  const [retain, setRetain] = useState(initial.retain_original);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const snippet = `<script src="${initial.iframe_url}/widget.js" data-apuris-key="${initial.widget_key}" async></script>`;
  async function save(event: FormEvent) {
    event.preventDefault();
    setSaving(true);
    setError("");
    try {
      const result = unwrap(
        await api.PUT("/api/v1/chat/widget/settings", {
          body: {
            allowed_origins: origins
              .split("\n")
              .map((value) => value.trim())
              .filter(Boolean),
            identity_public_key: identity.trim() || null,
            retain_original: retain,
          },
        }),
      );
      setOrigins(result.allowed_origins.join("\n"));
      toast.push({ title: "Chat settings saved", tone: "good" });
    } catch (e) {
      setError(e instanceof Error ? e.message : "We couldn't save chat settings.");
    } finally {
      setSaving(false);
    }
  }
  return (
    <Card>
      <h2>Chat and widget</h2>
      <form onSubmit={(event) => void save(event)}>
        <Textarea
          label="Allowed origins (one per line)"
          rows={4}
          value={origins}
          placeholder="https://support.example.com"
          onChange={(event) => setOrigins(event.target.value)}
        />
        <Textarea
          label="Widget identity public key (optional)"
          rows={5}
          value={identity}
          onChange={(event) => setIdentity(event.target.value)}
        />
        <Checkbox
          label="Retain encrypted originals of customer messages"
          checked={retain}
          onChange={(event) => setRetain(event.target.checked)}
        />
        <Textarea label="Embed code" value={snippet} readOnly rows={3} />
        {error && <p role="alert">{error}</p>}
        <Button type="submit" loading={saving}>
          Save chat settings
        </Button>
      </form>
    </Card>
  );
}
