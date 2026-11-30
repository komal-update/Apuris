import { unwrap } from "@apuris/api-client";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";

import { api, session } from "../api";
import { PortalAuthContext, type CustomerAuth, type PortalState } from "./context";

export function PortalAuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<PortalState>({ status: "loading" });

  useEffect(() => {
    let cancelled = false;
    void session.refresh().then(async (token) => {
      if (cancelled) return;
      if (!token) return setState({ status: "signedOut" });
      try {
        const me = unwrap(await api.GET("/api/v1/portal/me"));
        if (!cancelled) setState({ status: "signedIn", customer: me.customer });
      } catch {
        if (!cancelled) setState({ status: "signedOut" });
      }
    });
    const off = session.onExpired(() => setState({ status: "signedOut" }));
    return () => {
      cancelled = true;
      off();
    };
  }, []);

  const signIn = useCallback((response: CustomerAuth) => {
    session.setAccessToken(response.access_token);
    setState({ status: "signedIn", customer: response.customer });
  }, []);

  const signOut = useCallback(async () => {
    try {
      await api.POST("/api/v1/portal/auth/logout");
    } finally {
      session.setAccessToken(null);
      setState({ status: "signedOut" });
    }
  }, []);

  const value = useMemo(() => ({ state, signIn, signOut }), [state, signIn, signOut]);
  return <PortalAuthContext.Provider value={value}>{children}</PortalAuthContext.Provider>;
}
