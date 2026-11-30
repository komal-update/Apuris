# 0004: Portal tenant hostnames in development

**Status:** Accepted, 2026-11-28

## Context
Each tenant's portal is addressed by subdomain (`<slug>.<base domain>`). The brief's
example `tunewave.apuris.local` needs `/etc/hosts` edits for every tenant.

## Decision
In development, serve the portal at `<slug>.localhost:5174`. Browsers resolve
`*.localhost` to loopback without configuration. The base domain is configurable for
other environments (for example `*.apuris.app`). The portal reads the slug from the
first hostname label (`portal/src/tenant.ts`).

## Consequences
- No per-tenant setup on developer machines, Playwright or CI.
- Cookies are per host. The portal's session cookie is scoped to the tenant's
  subdomain, which also keeps customers of different tenants apart in one browser.
