import { ApiError, unwrap } from "@apuris/api-client";
import { applyTheme, brandStyle, storedTheme, type ThemePreference } from "@apuris/ui";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, Outlet } from "react-router-dom";

import { api } from "../api";
import { usePortalAuth } from "../auth/usePortalAuth";
import { tenantSlugFromHost } from "../tenant";
import styles from "./Help.module.css";
import { TenantContext, useTenant } from "./TenantContext";

const NEXT_THEME: Record<ThemePreference, ThemePreference> = {
  system: "light",
  light: "dark",
  dark: "system",
};

/** Resolves the tenant from the subdomain, applies its branding and frames every page. */
export function TenantLayout({ hostname = window.location.hostname }: { hostname?: string }) {
  const slug = tenantSlugFromHost(hostname);
  const branding = useQuery({
    queryKey: ["branding", slug],
    enabled: slug !== null,
    retry: false,
    staleTime: 5 * 60_000,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/portal/tenants/{slug}", { params: { path: { slug: slug ?? "" } } }),
      ),
  });

  if (!slug || branding.isError) {
    const missing = !slug || (branding.error instanceof ApiError && branding.error.status === 404);
    return (
      <main className={styles.standalone}>
        <h1>{missing ? "Help centre not found" : "Something went wrong"}</h1>
        <p>
          {missing
            ? slug
              ? `There's no help centre at “${slug}”. Check the address.`
              : "Open your company's help centre at <company>.localhost:5174."
            : "Try again in a moment."}
        </p>
      </main>
    );
  }
  // Pages only need the slug to start loading, so they render while the branding
  // request is still in flight (one round trip less on slow networks).
  const tenant = branding.data ?? { name: "", slug, brand_color: null, logo_url: null };
  return (
    <TenantContext.Provider value={tenant}>
      <div className={styles.shell} style={brandStyle(tenant.brand_color)}>
        <a href="#main" className={styles.skip}>
          Skip to content
        </a>
        <Header />
        <main id="main" className={styles.main} tabIndex={-1}>
          <Outlet />
        </main>
        <footer className={styles.footer}>
          <span>{tenant.name} Help Centre</span>
        </footer>
      </div>
    </TenantContext.Provider>
  );
}

function Header() {
  const { state, signOut } = usePortalAuth();
  const [theme, setTheme] = useState<ThemePreference>(storedTheme);
  const cycleTheme = () => {
    const next = NEXT_THEME[theme];
    applyTheme(next);
    setTheme(next);
  };
  const tenant = useTenant();
  return (
    <header className={styles.topbar}>
      <Link to="/" className={styles.brand}>
        {tenant.logo_url ? (
          <img src={tenant.logo_url} alt="" className={styles.logo} />
        ) : (
          <span className={styles.mark} aria-hidden="true">
            {tenant.name.slice(0, 1).toUpperCase()}
          </span>
        )}
        <span>
          {tenant.name} <span className={styles.brandSub}>Help</span>
        </span>
      </Link>
      <nav aria-label="Account" className={styles.headerNav}>
        <Link className={styles.headerLink} to="/chat">
          Chat
        </Link>
        <button
          type="button"
          className={styles.headerButton}
          onClick={cycleTheme}
          aria-label={`Theme: ${theme}. Change theme`}
          title={`Theme: ${theme}`}
        >
          <span aria-hidden="true">{theme === "dark" ? "☾" : theme === "light" ? "☀" : "◐"}</span>
        </button>
        {state.status === "signedIn" ? (
          <>
            <Link className={styles.headerLink} to="/tickets">
              Your tickets
            </Link>
            <button type="button" className={styles.headerButton} onClick={() => void signOut()}>
              Sign out
            </button>
          </>
        ) : state.status === "signedOut" ? (
          <Link className={styles.headerLink} to="/login">
            Sign in
          </Link>
        ) : null}
      </nav>
    </header>
  );
}
