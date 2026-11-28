import { ApiError, unwrap } from "@relay/api-client";
import { brandStyle, Card } from "@relay/ui";
import { useQuery } from "@tanstack/react-query";

import { api } from "../api";
import { usePortalAuth } from "../auth/usePortalAuth";
import { tenantSlugFromHost } from "../tenant";
import { HelpCentrePage } from "./HelpCentrePage";
import { LoginPage } from "./LoginPage";
import styles from "./Page.module.css";

export function HomePage({ hostname = window.location.hostname }: { hostname?: string }) {
  const slug = tenantSlugFromHost(hostname);
  const { state } = usePortalAuth();
  const branding = useQuery({
    queryKey: ["branding", slug],
    enabled: slug !== null,
    retry: false,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/portal/tenants/{slug}", { params: { path: { slug: slug ?? "" } } }),
      ),
  });

  if (!slug) {
    return (
      <main className={styles.centered}>
        <Card className={styles.panel} title="Help centre" headingLevel={1}>
          <p className={styles.muted}>
            Open your company&apos;s help centre at <code>&lt;company&gt;.localhost:5174</code>.
          </p>
        </Card>
      </main>
    );
  }
  if (branding.isError) {
    const missing = branding.error instanceof ApiError && branding.error.status === 404;
    return (
      <main className={styles.centered}>
        <Card
          className={styles.panel}
          title={missing ? "Help centre not found" : "Something went wrong"}
          headingLevel={1}
        >
          <p className={styles.muted}>
            {missing
              ? `There's no help centre at ${slug}. Check the address.`
              : "Try again in a moment."}
          </p>
        </Card>
      </main>
    );
  }
  if (branding.isPending || state.status === "loading") {
    return (
      <main className={styles.centered} role="status">
        Loading…
      </main>
    );
  }

  const tenant = branding.data;
  return (
    <div className={styles.branded} style={brandStyle(tenant.brand_color)}>
      <header className={styles.topbar}>
        {tenant.logo_url ? (
          <img src={tenant.logo_url} alt={`${tenant.name} logo`} className={styles.logo} />
        ) : (
          <span className={styles.mark} aria-hidden="true">
            {tenant.name.slice(0, 1).toUpperCase()}
          </span>
        )}
        <span className={styles.tenantName}>{tenant.name}</span>
      </header>
      <main className={styles.content}>
        {state.status === "signedIn" ? (
          <HelpCentrePage branding={tenant} customer={state.customer} />
        ) : (
          <LoginPage branding={tenant} />
        )}
      </main>
    </div>
  );
}
