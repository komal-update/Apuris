import { unwrap } from "@apuris/api-client";
import { Badge, Button } from "@apuris/ui";
import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { NavLink, Outlet } from "react-router-dom";

import { api } from "../api";
import { useAuth, useCan, useMe } from "../auth/useAuth";
import { cx } from "../lib/cx";
import styles from "./AppShell.module.css";

const NAV = [
  { to: "/", label: "Dashboard", end: true },
  { to: "/tickets", label: "Tickets" },
  { to: "/analytics/alerts", label: "Analytics alerts" },
  { to: "/sla", label: "SLA" },
  { to: "/onboarding", label: "Onboarding" },
  { to: "/issue-tree", label: "Issue tree" },
  { to: "/kb", label: "Knowledge base" },
  { to: "/team", label: "Team" },
  { to: "/settings", label: "Settings" },
];

export function AppShell() {
  const me = useMe();
  const canManageRouting = useCan("onboarding:write");
  const { signOut } = useAuth();
  const notifications = useQuery({
    queryKey: ["notifications"],
    queryFn: async () => unwrap(await api.GET("/api/v1/notifications")),
    refetchInterval: 30_000,
  });
  useEffect(() => {
    void api.PUT("/api/v1/presence", { body: { status: "online", capacity: 10 } });
    const away = () => {
      if (document.visibilityState === "hidden") {
        void api.PUT("/api/v1/presence", { body: { status: "away", capacity: 10 } });
      } else {
        void api.PUT("/api/v1/presence", { body: { status: "online", capacity: 10 } });
      }
    };
    document.addEventListener("visibilitychange", away);
    return () => document.removeEventListener("visibilitychange", away);
  }, []);
  return (
    <div className={styles.shell}>
      <a href="#main" className={styles.skip}>
        Skip to content
      </a>
      <aside className={styles.sidebar}>
        <div className={styles.workspace}>
          <span className={styles.mark} aria-hidden="true">
            {me.tenant.name.slice(0, 1).toUpperCase()}
          </span>
          <div>
            <div className={styles.workspaceName}>{me.tenant.name}</div>
            <div className={styles.slug}>{me.tenant.slug}</div>
          </div>
        </div>
        <nav aria-label="Main">
          <ul className={styles.nav}>
            {[...NAV, ...(canManageRouting ? [{ to: "/routing", label: "Routing" }] : [])].map(
              (item) => (
                <li key={item.to}>
                  <NavLink
                    to={item.to}
                    end={item.end}
                    className={({ isActive }) => cx(styles.link, isActive && styles.active)}
                  >
                    {item.label}
                  </NavLink>
                </li>
              ),
            )}
          </ul>
        </nav>
        <div className={styles.user}>
          <details>
            <summary>
              Notifications {notifications.data?.unread ? `(${notifications.data.unread})` : ""}
            </summary>
            <ul>
              {(notifications.data?.items ?? []).slice(0, 5).map((item) => (
                <li key={item.id}>
                  {item.ticket_id ? (
                    <a href={`/tickets/${item.ticket_id}`}>{item.type}</a>
                  ) : (
                    item.type
                  )}
                </li>
              ))}
            </ul>
          </details>
          <div className={styles.userName}>{me.user.full_name}</div>
          <div className={styles.userMeta}>
            <span className={styles.email}>{me.user.email}</span>
            <Badge tone="accent">{me.roles[0] ?? "member"}</Badge>
          </div>
          <Button variant="ghost" size="sm" onClick={() => void signOut()}>
            Sign out
          </Button>
        </div>
      </aside>
      <main id="main" className={styles.main} tabIndex={-1}>
        <Outlet />
      </main>
    </div>
  );
}
