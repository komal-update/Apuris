/**
 * The portal is served per tenant at <slug>.<base domain>, e.g. tunewave.localhost:5174
 * in development. Returns null on the bare domain.
 */
export function tenantSlugFromHost(hostname: string): string | null {
  const labels = hostname.toLowerCase().split(".");
  if (labels.length < 2) return null;
  const slug = labels[0]!;
  return /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(slug) && slug !== "www" ? slug : null;
}
