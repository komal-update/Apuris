import { brandStyle } from "@apuris/ui";
import { useQuery } from "@tanstack/react-query";
import { unwrap } from "@apuris/api-client";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { api } from "../api";
import { TenantContext } from "../help/TenantContext";
import { tenantSlugFromHost } from "../tenant";
import { ChatPanel } from "./ChatPanel";
import type { Identity } from "./transport";

export function ChatPage() {
  const [params] = useSearchParams();
  return (
    <ChatPanel issue={params.get("issue") ?? undefined} query={params.get("q") ?? undefined} />
  );
}

export function WidgetPage() {
  const [params] = useSearchParams();
  const key = params.get("key") ?? "";
  const slug = tenantSlugFromHost(window.location.hostname) ?? "";
  const [embed, setEmbed] = useState<Identity>();
  const tenant = useQuery({
    queryKey: ["branding", slug],
    enabled: !!slug,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/portal/tenants/{slug}", {
          params: { path: { slug } },
        }),
      ),
  });
  useEffect(() => {
    if (window.parent === window || !key) return;
    const listen = (event: MessageEvent) => {
      if (
        event.source !== window.parent ||
        !["apuris-widget:init", "relay-widget:init"].includes(event.data?.type)
      )
        return;
      setEmbed(
        (current) =>
          current ?? {
            key,
            origin: event.origin,
            identity: typeof event.data.identity === "string" ? event.data.identity : undefined,
          },
      );
    };
    window.addEventListener("message", listen);
    window.parent.postMessage({ type: "apuris-widget:ready" }, "*");
    window.parent.postMessage({ type: "relay-widget:ready" }, "*");
    return () => window.removeEventListener("message", listen);
  }, [key]);
  if (!embed || !tenant.data) return <p role="status">Connecting to support…</p>;
  return (
    <TenantContext.Provider value={tenant.data}>
      <div style={brandStyle(tenant.data.brand_color)}>
        <ChatPanel embed={embed} />
      </div>
    </TenantContext.Provider>
  );
}
