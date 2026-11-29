import { Badge, Button } from "@relay/ui";
import { NavLink, Outlet } from "react-router-dom";

import { useAuth, useCan, useMe } from "../auth/useAuth";
import { cx } from "../lib/cx";
import styles from "./AppShell.module.css";

const NAV = [
  { to: "/", label: "Dashboard", end: true },
  { to: "/tickets", label: "Tickets" },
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
