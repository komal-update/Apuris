import type { Schemas } from "@apuris/api-client";
import { createContext } from "react";

export type Me = Schemas["MeResponse"];
export type AuthResponse = Schemas["AuthResponse"];

export type AuthState =
  { status: "loading" } | { status: "signedOut" } | { status: "signedIn"; me: Me };

export interface AuthApi {
  state: AuthState;
  signIn: (response: AuthResponse) => void;
  signOut: () => Promise<void>;
  reload: () => Promise<void>;
}

export const AuthContext = createContext<AuthApi | null>(null);
