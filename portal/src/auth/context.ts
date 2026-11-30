import type { Schemas } from "@apuris/api-client";
import { createContext } from "react";

export type Branding = Schemas["PortalBranding"];
export type Customer = Schemas["CustomerOut"];
export type CustomerAuth = Schemas["CustomerAuthResponse"];

export type PortalState =
  { status: "loading" } | { status: "signedOut" } | { status: "signedIn"; customer: Customer };

export interface PortalAuth {
  state: PortalState;
  signIn: (response: CustomerAuth) => void;
  signOut: () => Promise<void>;
}

export const PortalAuthContext = createContext<PortalAuth | null>(null);
