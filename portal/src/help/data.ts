import { unwrap, type Schemas } from "@apuris/api-client";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api } from "../api";
import { useTenant } from "./TenantContext";

export type HelpHome = Schemas["HelpHome"];
export type IssuePage = Schemas["IssuePage"];
export type SearchResults = Schemas["SearchResults"];

export function useHelpHome() {
  const { slug } = useTenant();
  return useQuery({
    queryKey: ["help", slug, "home"],
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/portal/tenants/{slug}/help", { params: { path: { slug } } })),
  });
}

export function useCategory(categorySlug: string) {
  const { slug } = useTenant();
  return useQuery({
    queryKey: ["help", slug, "category", categorySlug],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/portal/tenants/{slug}/help/categories/{category_slug}", {
          params: { path: { slug, category_slug: categorySlug } },
        }),
      ),
    retry: false,
  });
}

export function useIssue(issueSlug: string) {
  const { slug } = useTenant();
  return useQuery({
    queryKey: ["help", slug, "issue", issueSlug],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/portal/tenants/{slug}/help/issues/{issue_slug}", {
          params: { path: { slug, issue_slug: issueSlug } },
        }),
      ),
    enabled: Boolean(issueSlug),
    retry: false,
  });
}

export function useArticle(articleSlug: string) {
  const { slug } = useTenant();
  return useQuery({
    queryKey: ["help", slug, "article", articleSlug],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/portal/tenants/{slug}/help/articles/{article_slug}", {
          params: { path: { slug, article_slug: articleSlug } },
        }),
      ),
    retry: false,
  });
}

export function useHelpTree() {
  const { slug } = useTenant();
  return useQuery({
    queryKey: ["help", slug, "tree"],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/portal/tenants/{slug}/help/tree", { params: { path: { slug } } }),
      ),
  });
}

export function useDebounced<T>(value: T, ms = 250): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const id = window.setTimeout(() => setDebounced(value), ms);
    return () => window.clearTimeout(id);
  }, [value, ms]);
  return debounced;
}

/** Search as you type: debounced 250 ms, previous results kept while the next load. */
export function useSearch(query: string, limit = 5) {
  const { slug } = useTenant();
  const q = useDebounced(query.trim());
  return useQuery({
    queryKey: ["help", slug, "search", q, limit],
    enabled: q.length >= 2,
    placeholderData: keepPreviousData,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/portal/tenants/{slug}/help/search", {
          params: { path: { slug }, query: { q, limit } },
        }),
      ),
  });
}

const SESSION_KEY = "apuris.helpSession";

/** A random ID per browser session, so one visit's events can be grouped anonymously. */
export function helpSessionId(): string {
  try {
    const existing = sessionStorage.getItem(SESSION_KEY);
    if (existing) return existing;
    const id = crypto.randomUUID().replace(/-/g, "");
    sessionStorage.setItem(SESSION_KEY, id);
    return id;
  } catch {
    return crypto.randomUUID().replace(/-/g, "");
  }
}

export async function sendHelpEvent(
  slug: string,
  body: Omit<Schemas["HelpEventIn"], "session_id">,
): Promise<void> {
  try {
    await api.POST("/api/v1/portal/tenants/{slug}/help/events", {
      params: { path: { slug } },
      body: { ...body, session_id: helpSessionId() },
    });
  } catch {
    /* events are best-effort; never bother the customer about them */
  }
}

/** Page <title> and meta description, for SEO and screen readers. */
export function useDocumentMeta(title: string | undefined, description?: string) {
  const { name } = useTenant();
  useEffect(() => {
    document.title = title ? `${title} | ${name} Help` : `${name} Help Centre`;
    let meta = document.querySelector<HTMLMetaElement>('meta[name="description"]');
    if (!meta) {
      meta = document.createElement("meta");
      meta.name = "description";
      document.head.appendChild(meta);
    }
    meta.content = description || `Answers and help from ${name}.`;
  }, [title, description, name]);
}
