import { useEffect, useState } from "react";
import { API_BASE_URL, tokenStore } from "@/lib/apiClient";

export interface DomainEvent {
  id: number;
  decision_id: number | null;
  event_type: string;
  entity_type: string;
  entity_id: number | null;
  actor: string;
  metadata: Record<string, unknown>;
  created_at: string;
}

export type StreamStatus = "connecting" | "open" | "unavailable";

const MAX_EVENTS = 100;

/**
 * Authenticated server-sent events for the caller's deals.
 *
 * The stream requires a bearer token, which the browser EventSource API cannot
 * send, so it is read with fetch() and parsed here. Phase 0 also fixed the
 * backend to send JSON (it sent Python reprs). The list is capped and
 * de-duplicated.
 */
export function useEventStream(decisionId?: number) {
  const [events, setEvents] = useState<DomainEvent[]>([]);
  const [status, setStatus] = useState<StreamStatus>("connecting");

  useEffect(() => {
    const controller = new AbortController();
    let retryTimer: ReturnType<typeof setTimeout> | undefined;

    const connect = async (attempt: number) => {
      try {
        const token = tokenStore.getAccess();
        const response = await fetch(`${API_BASE_URL}/api/v1/events/stream`, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
          signal: controller.signal,
        });
        if (!response.ok || !response.body) throw new Error(`stream ${response.status}`);
        setStatus("open");

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = "";
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const frames = buffer.split(/\r?\n\r?\n/);
          buffer = frames.pop() ?? "";
          for (const frame of frames) {
            const data = frame
              .split(/\r?\n/)
              .filter((line) => line.startsWith("data:"))
              .map((line) => line.slice(5).trimStart())
              .join("\n");
            if (!data) continue;
            try {
              const event = JSON.parse(data) as DomainEvent;
              if (decisionId !== undefined && event.decision_id !== decisionId) continue;
              setEvents((prev) => (prev.some((e) => e.id === event.id) ? prev : [event, ...prev].slice(0, MAX_EVENTS)));
            } catch {
              // ignore malformed frames
            }
          }
        }
        throw new Error("stream closed");
      } catch {
        if (controller.signal.aborted) return;
        setStatus("unavailable");
        const delay = Math.min(30_000, 1_000 * 2 ** attempt);
        retryTimer = setTimeout(() => void connect(attempt + 1), delay);
      }
    };

    void connect(0);
    return () => {
      controller.abort();
      if (retryTimer) clearTimeout(retryTimer);
    };
  }, [decisionId]);

  return { events, status };
}
