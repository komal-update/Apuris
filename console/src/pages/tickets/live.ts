import { unwrap } from "@apuris/api-client";
import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";

import { api } from "../../api";

interface Collaborator {
  user_id: string;
  user_name: string;
  typing: boolean;
}

export function useTicketLive(ticketId?: string, currentUserId?: string) {
  const queryClient = useQueryClient();
  const socket = useRef<WebSocket | null>(null);
  const [collaborators, setCollaborators] = useState<Collaborator[]>([]);

  useEffect(() => {
    let stopped = false;
    let retry: number | undefined;
    const connect = async () => {
      try {
        const { token } = unwrap(await api.POST("/api/v1/live/token"));
        if (stopped) return;
        const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
        const ws = new WebSocket(
          `${protocol}//${window.location.host}/api/v1/live?token=${encodeURIComponent(token)}`,
        );
        socket.current = ws;
        ws.onopen = () => {
          if (ticketId) ws.send(JSON.stringify({ type: "viewing", ticket_id: ticketId }));
        };
        ws.onmessage = (event) => {
          const message = JSON.parse(String(event.data)) as {
            type: string;
            ticket_id?: string;
            user_id?: string;
            user_name?: string;
            active?: boolean;
          };
          if (message.type.startsWith("ticket.")) {
            void queryClient.invalidateQueries({ queryKey: ["tickets"] });
            void queryClient.invalidateQueries({ queryKey: ["notifications"] });
          }
          if (
            ticketId &&
            message.ticket_id === ticketId &&
            (message.type === "viewing" || message.type === "typing") &&
            message.user_id &&
            message.user_name &&
            message.user_id !== currentUserId
          ) {
            setCollaborators((current) => {
              const rest = current.filter((item) => item.user_id !== message.user_id);
              if (!message.active) return rest;
              return [
                ...rest,
                {
                  user_id: message.user_id!,
                  user_name: message.user_name!,
                  typing: message.type === "typing",
                },
              ];
            });
          }
        };
        ws.onclose = () => {
          if (!stopped) retry = window.setTimeout(() => void connect(), 2000);
        };
      } catch {
        if (!stopped) retry = window.setTimeout(() => void connect(), 5000);
      }
    };
    void connect();
    return () => {
      stopped = true;
      if (retry) window.clearTimeout(retry);
      if (socket.current?.readyState === WebSocket.OPEN && ticketId) {
        socket.current.send(
          JSON.stringify({ type: "viewing", ticket_id: ticketId, active: false }),
        );
      }
      socket.current?.close();
    };
  }, [currentUserId, queryClient, ticketId]);

  const setTyping = useCallback(
    (active: boolean) => {
      if (ticketId && socket.current?.readyState === WebSocket.OPEN) {
        socket.current.send(JSON.stringify({ type: "typing", ticket_id: ticketId, active }));
      }
    },
    [ticketId],
  );

  return { collaborators, setTyping };
}
