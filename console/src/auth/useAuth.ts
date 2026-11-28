import { useContext } from "react";

import { AuthContext, type AuthApi, type Me } from "./context";

export function useAuth(): AuthApi {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}

/** The signed-in user. Only call below <RequireAuth>. */
export function useMe(): Me {
  const { state } = useAuth();
  if (state.status !== "signedIn") throw new Error("useMe needs a signed-in user");
  return state.me;
}

export function useCan(permission: string): boolean {
  return useMe().permissions.includes(permission);
}
