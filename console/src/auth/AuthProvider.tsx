import { unwrap } from "@apuris/api-client";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";

import { api, session } from "../api";
import { rememberWorkspace } from "../lib/forms";
import { AuthContext, type AuthResponse, type AuthState } from "./context";

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>({ status: "loading" });
  const queryClient = useQueryClient();

  const reload = useCallback(async () => {
    try {
      const me = unwrap(await api.GET("/api/v1/auth/me"));
      setState({ status: "signedIn", me });
    } catch {
      setState({ status: "signedOut" });
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    // Restore the session from the refresh cookie on first load.
    void session.refresh().then(async (token) => {
      if (cancelled) return;
      if (!token) setState({ status: "signedOut" });
      else await reload();
    });
    const off = session.onExpired(() => {
      queryClient.clear();
      setState({ status: "signedOut" });
    });
    return () => {
      cancelled = true;
      off();
    };
  }, [queryClient, reload]);

  const signIn = useCallback((response: AuthResponse) => {
    const { access_token: token, user, tenant, roles, permissions } = response;
    session.setAccessToken(token);
    rememberWorkspace(tenant.slug);
    setState({ status: "signedIn", me: { user, tenant, roles, permissions } });
  }, []);

  const signOut = useCallback(async () => {
    try {
      await api.POST("/api/v1/auth/logout");
    } finally {
      session.setAccessToken(null);
      queryClient.clear();
      setState({ status: "signedOut" });
    }
  }, [queryClient]);

  const value = useMemo(
    () => ({ state, signIn, signOut, reload }),
    [state, signIn, signOut, reload],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
