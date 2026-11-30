import { unwrap, type Schemas } from "@apuris/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, session } from "../api";

export type Ticket = Schemas["TicketDetail"];
export type TicketSummary = Schemas["TicketSummary"];
export type FileRef = Schemas["FileRefIn"];

export const MAX_FILES = 5;
export const MAX_FILE_BYTES = 10 * 1024 * 1024;
export const ACCEPT = ".png,.jpg,.jpeg,.gif,.webp,.pdf";

export const STATUS_LABELS: Record<string, string> = {
  submitted: "Submitted",
  with_team: "With team",
  in_progress: "In progress",
  waiting_on_customer: "Waiting on you",
  resolved: "Resolved",
  closed: "Closed",
};

export function useMyTickets() {
  return useQuery({
    queryKey: ["my-tickets"],
    queryFn: async () => unwrap(await api.GET("/api/v1/portal/tickets")),
  });
}

export function useMyTicket(id: string) {
  return useQuery({
    queryKey: ["my-tickets", id],
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/portal/tickets/{ticket_id}", {
          params: { path: { ticket_id: id } },
        }),
      ),
    retry: false,
    refetchInterval: 10_000,
  });
}

/** Presign, then POST the file straight to storage. Returns what the API needs. */
export async function uploadAttachment(file: File): Promise<FileRef> {
  const presigned = unwrap(
    await api.POST("/api/v1/portal/tickets/attachments/presign", {
      body: { filename: file.name, size_bytes: file.size },
    }),
  );
  const form = new FormData();
  for (const [key, value] of Object.entries(presigned.fields)) form.append(key, value);
  form.append("file", file);
  const resp = await fetch(presigned.url, { method: "POST", body: form });
  if (!resp.ok) throw new Error(`We couldn't upload ${file.name}. Try again.`);
  return { file_key: presigned.file_key, original_name: file.name };
}

export function useReply(ticketId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ body, files }: { body: string; files: File[] }) => {
      const attachments = await Promise.all(files.map(uploadAttachment));
      return unwrap(
        await api.POST("/api/v1/portal/tickets/{ticket_id}/comments", {
          params: { path: { ticket_id: ticketId } },
          body: { body_md: body, attachments },
        }),
      );
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["my-tickets"] }),
  });
}

export function useTransition(ticketId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (move: { to: Schemas["TransitionIn"]["to"]; reason?: string }) =>
      unwrap(
        await api.POST("/api/v1/portal/tickets/{ticket_id}/transition", {
          params: { path: { ticket_id: ticketId } },
          body: move,
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["my-tickets"] }),
  });
}

export function useSubmitCsat(ticketId: string, token?: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ score, comment }: { score: number; comment?: string }) =>
      token
        ? unwrap(
            await api.POST("/api/v1/portal/tickets/csat/{token}", {
              params: { path: { token } },
              body: { score, comment },
            }),
          )
        : unwrap(
            await api.POST("/api/v1/portal/tickets/{ticket_id}/csat", {
              params: { path: { ticket_id: ticketId } },
              body: { score, comment },
            }),
          ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["my-tickets", ticketId] }),
  });
}

export function useNotificationPreferences() {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: ["notification-preferences"],
    queryFn: async () => unwrap(await api.GET("/api/v1/portal/tickets/notification-preferences")),
  });
  const update = useMutation({
    mutationFn: async (body: Schemas["NotificationPreferences"]) =>
      unwrap(await api.PUT("/api/v1/portal/tickets/notification-preferences", { body })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["notification-preferences"] }),
  });
  return { ...query, update };
}

export async function streamTicketEvents(
  ticketId: string,
  onUpdate: () => void,
  signal: AbortSignal,
) {
  const token = await session.getAccessToken();
  const response = await session.fetch(
    new Request(`${window.location.origin}/api/v1/portal/tickets/${ticketId}/events`, {
      headers: { Authorization: `Bearer ${token}`, Accept: "text/event-stream" },
      signal,
    }),
  );
  if (!response.ok || !response.body) throw new Error("Ticket updates are unavailable");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (!signal.aborted) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const messages = buffer.split("\n\n");
    buffer = messages.pop() ?? "";
    if (messages.some((message) => message.startsWith("event: ticket"))) onUpdate();
  }
}

export async function downloadAttachment(ticketId: string, attachmentId: string) {
  const { url } = unwrap(
    await api.GET("/api/v1/portal/tickets/{ticket_id}/attachments/{attachment_id}/download", {
      params: { path: { ticket_id: ticketId, attachment_id: attachmentId } },
    }),
  );
  window.open(url, "_blank", "noopener");
}

export function formatDate(iso: string) {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** Checks one picked file; returns an error message or null. */
export function fileError(file: File): string | null {
  const ext = file.name.toLowerCase().slice(file.name.lastIndexOf("."));
  if (!ACCEPT.split(",").includes(ext)) return `${file.name}: attach images or PDFs only.`;
  if (file.size > MAX_FILE_BYTES) return `${file.name} is larger than 10 MB.`;
  return null;
}
