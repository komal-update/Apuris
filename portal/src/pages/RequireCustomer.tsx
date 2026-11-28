import type { ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";

import { usePortalAuth } from "../auth/usePortalAuth";

/** Raising and viewing tickets needs a signed-in customer; browsing help doesn't. */
export function RequireCustomer({ children }: { children: ReactNode }) {
  const { state } = usePortalAuth();
  const location = useLocation();
  if (state.status === "loading") return <p role="status">Loading…</p>;
  if (state.status === "signedOut") {
    const next = `${location.pathname}${location.search}`;
    return <Navigate to={`/login?next=${encodeURIComponent(next)}`} replace />;
  }
  return <>{children}</>;
}
