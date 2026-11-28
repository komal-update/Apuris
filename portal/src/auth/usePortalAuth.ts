import { useContext } from "react";

import { PortalAuthContext, type PortalAuth } from "./context";

export function usePortalAuth(): PortalAuth {
  const ctx = useContext(PortalAuthContext);
  if (!ctx) throw new Error("usePortalAuth must be used inside <PortalAuthProvider>");
  return ctx;
}
