"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Clock } from "lucide-react";
import { DealsService } from "@/services/deals";
import { errorMessage } from "@/lib/apiClient";
import { formatDateTime } from "@/lib/format";
import { useEventStream } from "@/hooks/useEventStream";
import { useAuth } from "@/context/AuthContext";
import { ErrorNotice } from "@/components/NotYetAvailable";
import type { Deal } from "@/types";

export default function BriefingPage() {
  const { user } = useAuth();
  const [deals, setDeals] = useState<Deal[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const { events, status } = useEventStream();

  useEffect(() => {
    DealsService.getDeals()
      .then(setDeals)
      .catch((e) => setError(errorMessage(e, "Could not load deals.")))
      .finally(() => setLoading(false));
  }, []);

  const recent = [...deals].sort((a, b) => (b.updated_at || "").localeCompare(a.updated_at || "")).slice(0, 5);

  return (
    <div className="max-w-4xl space-y-10 pb-12">
      <div>
        <h1 className="text-3xl font-semibold tracking-tight">Briefing</h1>
        <p className="text-muted-foreground mt-2">Signed in as {user?.name}.</p>
      </div>

      <section className="space-y-4" aria-labelledby="recent-deals">
        <div className="flex items-center justify-between">
          <h2 id="recent-deals" className="text-lg font-medium">Recently updated deals</h2>
          <Link href="/dashboard/deals" className="text-sm font-medium text-muted-foreground hover:text-foreground">
            View all deals →
          </Link>
        </div>
        {loading ? (
          <div className="h-24 rounded-lg bg-secondary animate-pulse" role="status" aria-label="Loading deals" />
        ) : error ? (
          <ErrorNotice message={`Could not load deals: ${error}`} />
        ) : recent.length > 0 ? (
          <ul className="border border-border/50 rounded-lg divide-y divide-border/50">
            {recent.map((deal) => (
              <li key={deal.id}>
                <Link href={`/dashboard/deals/${deal.id}`} className="p-4 flex items-center justify-between hover:bg-secondary/30 transition-colors">
                  <div>
                    <div className="font-medium">{deal.title}</div>
                    <div className="text-sm text-muted-foreground mt-0.5">Status: {deal.status ?? "—"}</div>
                  </div>
                  <span className="text-xs text-muted-foreground">Updated {formatDateTime(deal.updated_at)}</span>
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          <div className="text-sm text-muted-foreground p-6 border rounded-lg text-center bg-card">
            No deals yet. <Link className="underline" href="/onboarding">Create one</Link> by uploading a pitch deck.
          </div>
        )}
      </section>

      <section className="space-y-4" aria-labelledby="activity">
        <h2 id="activity" className="text-lg font-medium">Activity on your deals</h2>
        <p className="text-xs text-muted-foreground">
          Stream: {status === "open" ? "connected" : status === "connecting" ? "connecting…" : "unavailable (retrying)"}
        </p>
        <div aria-live="polite" className="grid grid-cols-1 gap-3">
          {events.length > 0 ? (
            events.map((event) => (
              <div key={event.id} className="p-4 border border-border/50 rounded-lg bg-card">
                <div className="flex justify-between items-start">
                  <h3 className="font-semibold text-sm">{event.event_type}</h3>
                  <span className="text-[10px] text-muted-foreground flex items-center gap-1">
                    <Clock className="w-3 h-3" aria-hidden="true" />
                    {formatDateTime(event.created_at)}
                  </span>
                </div>
                <p className="text-xs text-muted-foreground mt-1">Deal #{event.decision_id} · {event.actor}</p>
              </div>
            ))
          ) : (
            <div className="p-6 text-center text-sm text-muted-foreground border rounded-lg border-dashed">
              No activity has been published for your deals in this session.
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
