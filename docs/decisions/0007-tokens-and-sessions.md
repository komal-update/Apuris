# 0007: Access tokens, refresh cookies and sessions

**Status:** Accepted, 2026-11-28

## Context
Staff and customers both sign in. The brief asks for a 15-minute JWT, a rotating
refresh token in an httpOnly cookie, revocable sessions and per-IP/per-email rate
limits, and that customers and staff can never use each other's endpoints.

## Decision
- **Access token**: HS256 JWT, 15 minutes, claims `sub`, `typ` (`user`|`customer`),
  `tid`, `sid`. Kept in memory by the browser only. Every request also checks that the
  `auth_session` row is live and the user is active, so logout and deactivation take
  effect immediately rather than after 15 minutes.
- **Refresh token**: `<tenant>.<session>.<secret>` in an httpOnly, Secure,
  SameSite=Lax cookie. Staff cookie `apuris_refresh` on path `/api/v1/auth`; customer
  cookie `apuris_portal_refresh` on path `/api/v1/portal/auth`. Only `sha256(secret)` is
  stored. Every refresh rotates the secret. Presenting a superseded secret revokes the
  session (likely theft), except within 20 seconds of a rotation, when it returns an
  access token without changing the cookie. This covers two tabs refreshing at once.
- **Separation**: `current_staff` rejects customer tokens with 403 `staff_only`;
  `current_customer` rejects staff tokens with 403 `customer_only`. The refresh
  endpoints check the session's `principal_type`.
- **Passwords**: argon2id (`argon2-cffi` defaults), rehashed on login when parameters
  change. Unknown accounts are verified against a dummy hash to equalise timing.
- **Rate limits**: fixed windows in Redis per IP and per workspace+email, on login,
  password reset and code request/verify. Behind proxies (`TRUST_FORWARDED_FOR`), the
  client IP is the `X-Forwarded-For` entry `TRUSTED_PROXY_HOPS` from the right, never the
  client-written leftmost one. They fail
  open (log a warning) if Redis is down.
- **Single-use secrets**: invitation tokens are stored hashed in `invitation`. Password
  reset tokens and customer one-time codes live in Redis with a TTL. A code is stored
  as an HMAC digest in a hash whose attempt counter is incremented atomically
  (`HINCRBY`) before comparing, so concurrent guesses still get at most 5 tries; only
  the request that deletes the code signs in. Reset revokes every session of the user.
- **Email**: a pluggable `EmailBackend`; `console` logs messages in development,
  `smtp` sends them.

## Consequences
- The console and portal call `/refresh` on load to restore a session and retry once
  on 401 (`packages/api-client/src/session.ts`).
- `api_key` exists for later server-to-server access; no endpoints use it yet.
