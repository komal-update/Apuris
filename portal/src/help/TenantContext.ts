import type { Schemas } from "@apuris/api-client";
import { createContext, useContext } from "react";

export type Branding = Schemas["PortalBranding"];

export const TenantContext = createContext<Branding | null>(null);

export function useTenant(): Branding {
  const tenant = useContext(TenantContext);
  if (!tenant) throw new Error("useTenant must be used inside the tenant layout");
  return tenant;
}
