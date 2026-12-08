"use client";

import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "@/lib/apiClient";
import {
  ConsumerDiscoveryService,
  type CollectionJob,
  type DiscoveryRun,
  type DiscoveryStatus,
  type ReviewRecord,
} from "@/services/consumerDiscovery";

const ACTIVE = new Set(["queued", "discovering", "collecting", "analysing"]);
const STATUS_STYLE: Record<string, string> = {
  succeeded: "text-green-700", partial: "text-amber-700", failed: "text-red-700", unavailable: "text-gray-500",
  skipped: "text-gray-500", blocked_budget: "text-red-700", blocked_config: "text-red-700", cancelled: "text-gray-500",
  running: "text-blue-700", planned: "text-blue-700",
  blocked_policy: "text-amber-700", not_found: "text-gray-500", inaccessible: "text-gray-500",
  unsupported: "text-gray-500",
};
// Coverage outcome of a job (backend consumer_intel/discovery/coverage.py). A source blocked by the collection
// policy is a deliberate decision and is never shown as a technical failure.
const COVERAGE_TEXT: Record<string, string> = {
  collected: "collected", blocked_by_policy: "blocked by policy", not_found: "not found", inaccessible: "inaccessible",
  not_supported: "not supported", collection_failed: "collection failed", not_run: "not run", pending: "pending",
  unclassified: "unclassified",
};
const list = (s: string) => s.split(",").map((x) => x.trim()).filter(Boolean);

function ModeBadge({ mode, verified }: { mode: string; verified?: boolean }) {
  if (mode === "mock")
    return <span className="rounded bg-amber-100 px-2 py-0.5 text-xs font-semibold text-amber-900">MOCK — synthetic Apify data</span>;
  return (
    <span className="rounded bg-blue-100 px-2 py-0.5 text-xs font-semibold text-blue-900">
      LIVE {verified ? "— verified (run + dataset retrieved)" : "— not yet verified"}
    </span>
  );
}

export function ConsumerDiscoveryPanel({ dealId }: { dealId: string }) {
  const [status, setStatus] = useState<DiscoveryStatus | null>(null);
  const [runs, setRuns] = useState<DiscoveryRun[]>([]);
  const [run, setRun] = useState<DiscoveryRun | null>(null);
  const [reviews, setReviews] = useState<{ items: ReviewRecord[]; total: number } | null>(null);
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [form, setForm] = useState({ brand: "", website: "", products: "", category: "", competitors: "", geography: "IN",
                                     date_from: "", date_to: "", mode: "live" as "live" | "mock", confirm: "" });

  const loadReviews = useCallback(async (f: Record<string, string>) => {
    try {
      setReviews(await ConsumerDiscoveryService.reviews(dealId, { limit: "50", ...f }));
    } catch {
      setReviews(null);
    }
  }, [dealId]);

  const load = useCallback(async () => {
    try {
      const [st, rs] = await Promise.all([ConsumerDiscoveryService.status(), ConsumerDiscoveryService.runs(dealId)]);
      setStatus(st);
      setRuns(rs.items);
      if (rs.items[0]) setRun(await ConsumerDiscoveryService.run(rs.items[0].id));
      if (!st.mock_available) setForm((f) => ({ ...f, mode: "live" }));
      // Live collection cannot run without a configured (approved) token: default to mock instead of offering
      // an action that would only be refused.
      else if (!st.apify_token_configured) setForm((f) => ({ ...f, mode: "mock" }));
    } catch (e) {
      setMsg(errorMessage(e, "Could not load consumer discovery."));
    }
  }, [dealId]);

  useEffect(() => { void Promise.resolve().then(() => { load(); loadReviews({}); }); }, [load, loadReviews]);

  useEffect(() => {
    if (!run || !ACTIVE.has(run.status)) return;
    const t = setInterval(async () => {
      const r = await ConsumerDiscoveryService.run(run.id);
      setRun(r);
      if (!ACTIVE.has(r.status)) { load(); loadReviews(filters); }
    }, 4000);
    return () => clearInterval(t);
  }, [run, load, loadReviews, filters]);

  const liveUnavailable = status !== null && !status.apify_token_configured;
  const capUsd = String(status?.default_limits?.max_spend_per_collection_usd ?? "2.00");
  const start = async (e: React.FormEvent) => {
    e.preventDefault();
    setMsg(null);
    try {
      const r = await ConsumerDiscoveryService.start(dealId, {
        brand: form.brand, website: form.website || undefined, products: list(form.products),
        category: form.category || undefined, competitors: list(form.competitors), geography: form.geography,
        date_from: form.date_from || undefined, date_to: form.date_to || undefined, mode: form.mode,
        confirm_spend_usd: form.mode === "live" ? form.confirm || undefined : undefined,
      });
      setRun(r);
      if (r.status === "blocked_config") setMsg(r.error);
      load();
    } catch (err) {
      setMsg(errorMessage(err, "Could not start discovery."));
    }
  };

  const jobs = run?.jobs ?? [];
  const disc = (run?.discovered ?? {}) as Record<string, { url?: string; name?: string; status?: string; title?: string | null }[] | string | null>;

  return (
    <section aria-labelledby="ci-discovery" className="space-y-4 border rounded p-4">
      <h3 id="ci-discovery" className="font-medium">Consumer intelligence — autonomous discovery (Apify)</h3>
      {status && (
        <p className="text-xs">
          Apify token: <b>{status.apify_token_configured ? "configured" : "NOT configured"}</b> ·
          live collection: <b>{status.live_collection_verified ? "verified" : "not yet verified"}</b> — {status.live_status_note}
        </p>
      )}
      {msg && <p className="text-sm text-red-700" role="alert">{msg}</p>}

      <form onSubmit={start} className="grid grid-cols-2 gap-2 text-sm">
        <input required placeholder="Brand name *" aria-label="Brand" className="border rounded px-2 py-1"
               value={form.brand} onChange={(e) => setForm({ ...form, brand: e.target.value })} />
        <input placeholder="Official website" aria-label="Website" className="border rounded px-2 py-1"
               value={form.website} onChange={(e) => setForm({ ...form, website: e.target.value })} />
        <input placeholder="Products (comma-separated)" aria-label="Products" className="border rounded px-2 py-1"
               value={form.products} onChange={(e) => setForm({ ...form, products: e.target.value })} />
        <input placeholder="Category (food, beauty, pet, fashion, wellness…)" aria-label="Category" className="border rounded px-2 py-1"
               value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })} />
        <input placeholder="Competitors (comma-separated)" aria-label="Competitors" className="border rounded px-2 py-1"
               value={form.competitors} onChange={(e) => setForm({ ...form, competitors: e.target.value })} />
        <input placeholder="Geography (ISO, e.g. IN)" aria-label="Geography" className="border rounded px-2 py-1"
               value={form.geography} onChange={(e) => setForm({ ...form, geography: e.target.value })} />
        <input type="date" aria-label="From" className="border rounded px-2 py-1"
               value={form.date_from} onChange={(e) => setForm({ ...form, date_from: e.target.value })} />
        <input type="date" aria-label="To" className="border rounded px-2 py-1"
               value={form.date_to} onChange={(e) => setForm({ ...form, date_to: e.target.value })} />
        <select aria-label="Mode" className="border rounded px-2 py-1" value={form.mode}
                onChange={(e) => setForm({ ...form, mode: e.target.value as "live" | "mock" })}>
          <option value="live" disabled={liveUnavailable}>
            {liveUnavailable ? "Live Apify collection — unavailable (not configured; needs owner approval)" : "Live Apify collection"}
          </option>
          {status?.mock_available && <option value="mock">Mock (synthetic demo data, labelled)</option>}
        </select>
        {form.mode === "live" && liveUnavailable ? (
          <span className="text-xs text-amber-800" data-testid="live-unavailable">
            Live collection is not available: no Apify token is configured. It needs the owner&apos;s approval.
          </span>
        ) : form.mode === "live" ? (
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={form.confirm === capUsd}
                   onChange={(e) => setForm({ ...form, confirm: e.target.checked ? capUsd : "" })} />
            I approve up to <b>{capUsd} USD</b> of Apify spend for this collection
          </label>
        ) : <span className="text-xs text-amber-800">Mock mode: no Apify call; every record is synthetic.</span>}
        <button type="submit" className="col-span-2 rounded bg-black px-3 py-2 font-semibold text-white"
                disabled={!form.brand || (form.mode === "live" && (liveUnavailable || form.confirm !== capUsd))}>
          DISCOVER CONSUMER REVIEWS
        </button>
      </form>

      {runs.length > 0 && (
        <div className="text-sm">
          Runs: {runs.map((r) => (
            <button key={r.id} className={`mr-2 underline ${run?.id === r.id ? "font-semibold" : ""}`}
                    onClick={async () => setRun(await ConsumerDiscoveryService.run(r.id))}>
              {new Date(r.created_at).toLocaleString()} ({r.mode}, {r.status})
            </button>
          ))}
        </div>
      )}

      {run && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <ModeBadge mode={run.mode} verified={run.live_verified} />
            <span className={STATUS_STYLE[run.status] ?? ""}>Status: <b>{run.status}</b>{run.stage ? ` (${run.stage})` : ""}</span>
            <span>Spend: {run.spend_usd} / cap {run.spend_cap_usd} USD</span>
            {ACTIVE.has(run.status) && (
              <button className="border rounded px-2" onClick={async () => setRun(await ConsumerDiscoveryService.cancel(run.id))}>Cancel</button>
            )}
            {!ACTIVE.has(run.status) && (
              <button className="border rounded px-2" onClick={async () => {
                try { setRun(await ConsumerDiscoveryService.rerun(run.id, run.mode === "live" ? run.spend_cap_usd : undefined)); }
                catch (e) { setMsg(errorMessage(e, "Could not re-run.")); }
              }}>Re-run (incremental)</button>
            )}
          </div>
          {run.error && <p className="text-sm text-red-700">{run.error}</p>}

          {run.discovered && (
            <details open>
              <summary className="cursor-pointer font-medium text-sm">Sources discovered</summary>
              <ul className="text-xs space-y-1">
                <li>Official site: {(disc.official_site as string) ?? "not found"}</li>
                {(["products", "social_profiles", "marketplace_listings", "reddit_threads", "youtube_videos", "competitors"] as const).map((k) => (
                  <li key={k}><b>{k.replace(/_/g, " ")}</b>: {((disc[k] as { url?: string; name?: string; status?: string }[]) ?? [])
                    .map((x) => `${x.name ?? x.url}${x.status ? ` [${x.status}]` : ""}`).join("; ") || "none"}</li>
                ))}
              </ul>
            </details>
          )}

          <JobsTable jobs={jobs} />
        </div>
      )}

      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <b>Review database</b> ({reviews?.total ?? 0})
          {(["platform", "sentiment", "product", "method"] as const).map((k) => (
            <input key={k} placeholder={k} aria-label={`Filter ${k}`} className="border rounded px-2 py-0.5 w-28"
                   value={filters[k] ?? ""} onChange={(e) => setFilters({ ...filters, [k]: e.target.value })} />
          ))}
          <input placeholder="search text" aria-label="Search reviews" className="border rounded px-2 py-0.5"
                 value={filters.q ?? ""} onChange={(e) => setFilters({ ...filters, q: e.target.value })} />
          <button className="border rounded px-2" onClick={() => loadReviews(Object.fromEntries(Object.entries(filters).filter(([, v]) => v)))}>Apply</button>
          <span className="ml-auto">Report:</span>
          {(["pdf", "docx", "markdown"] as const).map((f) => (
            <button key={f} className="border rounded px-2" onClick={() => ConsumerDiscoveryService.download(dealId, f).catch((e) => setMsg(errorMessage(e)))}>
              {f.toUpperCase()}
            </button>
          ))}
        </div>
        <table className="text-xs w-full">
          <thead><tr className="text-left"><th>Platform</th><th>Text (verbatim)</th><th>Rating</th><th>Date</th><th>Product</th>
            <th>Sentiment*</th><th>Method</th><th>Source</th></tr></thead>
          <tbody>
            {(reviews?.items ?? []).map((r) => (
              <tr key={r.id} className={r.verification_status === "synthetic" ? "bg-amber-500/10" : ""}>
                <td>{r.platform}{r.competitor ? ` (competitor: ${r.competitor})` : ""}</td>
                <td className="max-w-md">{(r.title ? `${r.title} — ` : "") + (r.text ?? "")}{r.duplicate_of ? " (duplicate)" : ""}</td>
                <td>{r.rating ?? "—"}</td>
                <td>{r.published_at?.slice(0, 10) ?? "—"}</td>
                <td>{r.product ?? "—"}</td>
                <td>{r.sentiment ?? "—"}</td>
                <td>{r.collection_method}{r.verification_status === "synthetic" ? " (synthetic)" : ""}</td>
                <td>{(r.url || r.source_url) ? <a className="underline" href={(r.url || r.source_url) as string} target="_blank" rel="noreferrer">open</a> : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="text-xs text-muted-foreground">*Sentiment is a rule-based classification, not a verified customer fact. Public reviews are not a representative sample of customers.</p>
      </div>
    </section>
  );
}

function JobsTable({ jobs }: { jobs: CollectionJob[] }) {
  if (!jobs.length) return null;
  return (
    <table className="text-xs w-full">
      <thead><tr className="text-left"><th>Phase</th><th>Source</th><th>Target</th><th>Mode</th><th>Outcome</th><th>Status</th>
        <th>Retrieved</th><th>Accepted</th><th>Dupes</th><th>Rejected</th><th>Actor / run</th><th>Reason</th></tr></thead>
      <tbody>
        {jobs.map((j) => (
          <tr key={j.id}>
            <td>{j.phase}</td>
            <td>{j.source}{j.competitor ? ` (${j.competitor})` : ""}</td>
            <td className="max-w-xs truncate">{j.target ?? j.query ?? "—"}</td>
            <td>{j.mode}</td>
            <td>{COVERAGE_TEXT[j.coverage] ?? j.coverage}</td>
            <td className={STATUS_STYLE[j.status] ?? ""}><b>{j.status}</b>{j.attempts > 1 ? ` (${j.attempts} attempts)` : ""}</td>
            <td>{j.retrieved}</td><td>{j.accepted}</td><td>{j.duplicates}</td><td>{j.rejected}</td>
            <td>{j.actor_id ?? "—"}{j.actor_run_id ? ` / ${j.actor_run_id}` : ""}</td>
            <td className="max-w-xs">{j.reason ?? ""}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
