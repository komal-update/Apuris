import { unwrap, type Schemas } from "@relay/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../api";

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
    mutationFn: async (to: Schemas["TransitionIn"]["to"]) =>
      unwrap(
        await api.POST("/api/v1/portal/tickets/{ticket_id}/transition", {
          params: { path: { ticket_id: ticketId } },
          body: { to },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["my-tickets"] }),
  });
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
