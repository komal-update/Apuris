import { Navigate, useSearchParams } from "react-router-dom";

import { usePortalAuth } from "../auth/usePortalAuth";
import { useDocumentMeta } from "../help/data";
import { useTenant } from "../help/TenantContext";
import { LoginPage } from "./LoginPage";
import styles from "./Page.module.css";

/** /login?next=/tickets/new: signs in, then returns to where the customer was going. */
export function SignInPage() {
  const tenant = useTenant();
  const { state } = usePortalAuth();
  const [params] = useSearchParams();
  const next = params.get("next");
  const safeNext = next && next.startsWith("/") && !next.startsWith("//") ? next : "/";
  useDocumentMeta("Sign in");
  if (state.status === "signedIn") return <Navigate to={safeNext} replace />;
  return (
    <div className={styles.loginWrap}>
      <LoginPage branding={tenant} />
    </div>
  );
}
