/**
 * Browser session handling shared by the console and the portal.
 *
 * The access token lives only in memory. The refresh token is an httpOnly cookie the
 * page can't read; `refresh()` trades it for a new access token. Concurrent callers
 * share one in-flight refresh, so a burst of 401s triggers a single rotation.
 */
export interface AuthSessionOptions {
  /** e.g. "/api/v1/auth/refresh" */
  refreshPath: string;
  /** Paths that must not trigger an automatic refresh-and-retry on 401. */
  noRetryPrefixes: string[];
  baseUrl?: string;
  fetch?: typeof fetch;
}

export interface AuthSession {
  getAccessToken(): string | null;
  setAccessToken(token: string | null): void;
  /** Returns a fresh access token, or null when the session has ended. */
  refresh(): Promise<string | null>;
  /** A fetch that adds nothing itself but retries once after refreshing on a 401. */
  fetch(input: Request): Promise<Response>;
  /** Called when a refresh fails, i.e. the user must sign in again. */
  onExpired(listener: () => void): () => void;
}

export function createAuthSession(options: AuthSessionOptions): AuthSession {
  let accessToken: string | null = null;
  let inFlight: Promise<string | null> | null = null;
  const listeners = new Set<() => void>();
  const doFetch = (req: Request) => (options.fetch ?? globalThis.fetch)(req);

  function expire() {
    accessToken = null;
    listeners.forEach((listener) => listener());
  }

  async function refresh(): Promise<string | null> {
    inFlight ??= (async () => {
      try {
        const res = await doFetch(
          new Request(`${options.baseUrl ?? ""}${options.refreshPath}`, {
            method: "POST",
            credentials: "include",
          }),
        );
        if (!res.ok) return null;
        const body = (await res.json()) as { access_token: string };
        accessToken = body.access_token;
        return accessToken;
      } catch {
        return null;
      } finally {
        inFlight = null;
      }
    })();
    return inFlight;
  }

  async function authFetch(input: Request): Promise<Response> {
    const path = new URL(input.url, "http://x").pathname;
    const retryable = !options.noRetryPrefixes.some((prefix) => path.startsWith(prefix));
    const retry = retryable ? input.clone() : null;
    const res = await doFetch(input);
    if (res.status !== 401 || !retry) return res;
    const token = await refresh();
    if (!token) {
      expire();
      return res;
    }
    retry.headers.set("Authorization", `Bearer ${token}`);
    return doFetch(retry);
  }

  return {
    getAccessToken: () => accessToken,
    setAccessToken: (token) => {
      accessToken = token;
    },
    refresh,
    fetch: authFetch,
    onExpired(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}
