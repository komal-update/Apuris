import type { components } from "@apuris/api-client";

import { session } from "../api";

export type Chat = components["schemas"]["ChatOut"];
export type Identity = { key: string; origin: string; identity?: string };

export function chatHeaders(resume?: string | null, embed?: Identity) {
  const headers = new Headers();
  const access = !embed && session.getAccessToken();
  if (access) headers.set("Authorization", `Bearer ${access}`);
  if (resume) headers.set("X-Chat-Resume", resume);
  if (embed) {
    headers.set("X-Widget-Key", embed.key);
    headers.set("X-Widget-Origin", embed.origin);
  }
  return headers;
}

export async function chatRequest<T>(
  url: string,
  headers: Headers,
  method = "GET",
  body?: object,
): Promise<T> {
  if (body) headers.set("Content-Type", "application/json");
  const request = () => fetch(url, { method, headers, body: body && JSON.stringify(body) });
  let response = await request();
  if (response.status === 401 && headers.has("Authorization")) {
    const token = await session.refresh();
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
      response = await request();
    }
  }
  if (!response.ok) {
    const failure = (await response.json().catch(() => null)) as {
      error?: { message?: string };
    } | null;
    throw new Error(failure?.error?.message ?? "We couldn't reach the support assistant.");
  }
  return (await response.json()) as T;
}

export async function readChatEvents(
  response: Response,
  onEvent: (type: string, data: string) => void,
) {
  if (!response.ok || !response.body) throw new Error("Chat updates are unavailable.");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return;
      pending += value;
      let end = pending.indexOf("\n\n");
      while (end >= 0) {
        const block = pending.slice(0, end);
        pending = pending.slice(end + 2);
        const type = block.match(/^event: (.+)$/m)?.[1];
        const data = block.match(/^data: (.+)$/m)?.[1];
        if (type && data) onEvent(type, data);
        end = pending.indexOf("\n\n");
      }
    }
  } finally {
    reader.releaseLock();
  }
}
