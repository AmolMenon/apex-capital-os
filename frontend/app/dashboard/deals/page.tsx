"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { DealsService } from "@/services/deals";
import { errorMessage } from "@/lib/apiClient";
import { formatDateTime } from "@/lib/format";
import { ErrorNotice } from "@/components/NotYetAvailable";
import type { Deal } from "@/types";

export default function DealsPipelinePage() {
  const [deals, setDeals] = useState<Deal[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    DealsService.getDeals()
      .then(setDeals)
      .catch((e) => setError(errorMessage(e, "Could not load deals.")))
      .finally(() => setLoading(false));
  }, []);

  return (
    <div className="max-w-5xl space-y-8">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-3xl font-semibold tracking-tight">Deals pipeline</h1>
          <p className="text-muted-foreground mt-2">Deals in your workspaces.</p>
        </div>
        <Link
          href="/onboarding"
          className="px-4 py-2 bg-primary text-primary-foreground font-medium rounded-md text-sm hover:bg-primary/90 transition-colors"
        >
          New deal
        </Link>
      </div>

      {error && <ErrorNotice message={`Could not load deals: ${error}`} />}

      <div className="border border-border/50 rounded-lg overflow-hidden bg-card">
        {loading ? (
          <div className="p-6 text-center text-muted-foreground animate-pulse" role="status">Loading pipeline…</div>
        ) : deals.length > 0 ? (
          <table className="w-full text-sm text-left">
            <thead className="bg-secondary/30 border-b border-border/50">
              <tr>
                <th scope="col" className="px-6 py-3 font-medium text-muted-foreground">Deal</th>
                <th scope="col" className="px-6 py-3 font-medium text-muted-foreground">Company</th>
                <th scope="col" className="px-6 py-3 font-medium text-muted-foreground">Status</th>
                <th scope="col" className="px-6 py-3 font-medium text-muted-foreground">Last updated</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/50">
              {deals.map((deal) => (
                <tr key={deal.id} className="hover:bg-secondary/20 transition-colors">
                  <td className="px-6 py-4 font-medium">
                    <Link href={`/dashboard/deals/${deal.id}`} className="hover:underline">{deal.title}</Link>
                  </td>
                  <td className="px-6 py-4 text-muted-foreground">{deal.subject?.name ?? "—"}</td>
                  <td className="px-6 py-4">
                    <span className="px-2.5 py-1 rounded-full bg-secondary text-foreground text-xs font-medium">{deal.status ?? "—"}</span>
                  </td>
                  <td className="px-6 py-4 text-muted-foreground">{formatDateTime(deal.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : !error ? (
          <div className="p-12 text-center text-muted-foreground">No deals yet. Click “New deal” to upload a pitch deck.</div>
        ) : null}
      </div>
    </div>
  );
}
