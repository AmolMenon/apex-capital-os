"use client";

import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "@/lib/apiClient";
import { formatDateTime } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { ResearchService, type Connector, type ResearchRun, type ResearchSource } from "@/services/research";

const STATUS_CLASS: Record<string, string> = {
  implemented: "text-emerald-700", delegated: "text-amber-700", not_implemented: "text-muted-foreground",
};
const QUALITY_CLASS: Record<string, string> = { high: "text-emerald-700", medium: "text-amber-700", low: "text-red-700" };

/** Governed research: external sources enter the deal only through registered connectors. Each source shows where
 * it came from, when it was retrieved, its provenance and quality (with the reason), whether it is stale, duplicated
 * or in conflict with other evidence, and the analyst's review. Rejecting a source excludes its document from search,
 * finance and later diligence runs and rejects its claims. Accepting a source does not verify its claims. */
export function ResearchTab({ dealId }: { dealId: string }) {
  const [connectors, setConnectors] = useState<Connector[]>([]);
  const [runs, setRuns] = useState<ResearchRun[] | null>(null);
  const [spent, setSpent] = useState("0");
  const [sources, setSources] = useState<ResearchSource[] | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [openLog, setOpenLog] = useState<string | null>(null);
  const [form, setForm] = useState({ connector: "offline_fixture", fixture: "brightleaf_synthetic", urls: "",
    allowlist: "", source_type: "company_website", max_items: 20, budget_usd: 0 });

  const load = useCallback(async () => {
    try {
      const [c, r, s] = await Promise.all([ResearchService.connectors(), ResearchService.runs(dealId),
        ResearchService.sources(dealId)]);
      setConnectors(c.items);
      setRuns(r.items);
      setSpent(r.spent_usd);
      setSources(s.items);
    } catch (e) {
      setMsg(errorMessage(e, "Could not load research."));
    }
  }, [dealId]);
  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  const act = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(true);
    setMsg(null);
    try {
      await fn();
      await load();
    } catch (e) {
      setMsg(`${label} failed: ${errorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const start = () => {
    const query: Record<string, unknown> = form.connector === "offline_fixture"
      ? { fixture: form.fixture.trim() }
      : { urls: form.urls.split(/\s+/).filter(Boolean), allowlist: form.allowlist.split(/[\s,]+/).filter(Boolean),
          source_type: form.source_type };
    void act("Research run", async () => {
      const run = await ResearchService.start(dealId, { connector: form.connector, query, max_items: form.max_items,
        budget_usd: form.budget_usd });
      setOpenLog(run.id);
      if (run.status === "refused" || run.status === "failed") setMsg(`Run ${run.status}: ${run.error}`);
    });
  };

  const review = (s: ResearchSource, action: "accepted" | "rejected" | "reopened") => {
    const q = { accepted: "Why is this source usable? (Accepting does not verify its claims.)",
      rejected: "Why reject this source? Its document will be excluded and its claims rejected.",
      reopened: "Why reopen this source?" }[action];
    const reason = window.prompt(q);
    if (!reason || reason.trim().length < 5) return;
    void act("Review", () => ResearchService.review(s.id, action, reason.trim()));
  };

  const runnable = connectors.filter((c) => c.status === "implemented");

  return (
    <div className="space-y-8" data-testid="research-tab">
      {msg && <p role="status" className="text-sm text-red-700">{msg}</p>}

      <section aria-labelledby="rs-conn" className="space-y-2">
        <h2 id="rs-conn" className="text-lg font-medium">Connectors</h2>
        <table className="w-full text-sm border border-border/50">
          <thead className="bg-secondary/30 text-left text-muted-foreground">
            <tr><th className="px-3 py-2">Connector</th><th className="px-3 py-2">Status</th><th className="px-3 py-2">Sources</th><th className="px-3 py-2">Notes</th></tr>
          </thead>
          <tbody className="divide-y divide-border/50">
            {connectors.map((c) => (
              <tr key={c.key}>
                <td className="px-3 py-2 font-medium">{c.key} <span className="text-xs text-muted-foreground">({c.mode})</span></td>
                <td className={`px-3 py-2 ${STATUS_CLASS[c.status]}`}>{c.status.replace("_", " ")}</td>
                <td className="px-3 py-2 text-xs">{c.source_types.join(", ")}</td>
                <td className="px-3 py-2 text-xs text-muted-foreground">{c.description}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section aria-labelledby="rs-start" className="space-y-2">
        <h2 id="rs-start" className="text-lg font-medium">Start a research run</h2>
        <p className="text-xs text-muted-foreground">Spent on research for this deal: {spent} USD. Live connectors refuse
          external hosts until live collection is approved.</p>
        <form className="grid grid-cols-2 gap-2 max-w-2xl text-sm" onSubmit={(e) => { e.preventDefault(); start(); }}>
          <label className="col-span-2">Connector{" "}
            <select aria-label="Connector" value={form.connector} onChange={(e) => setForm({ ...form, connector: e.target.value })}
              className="rounded-md border border-border bg-background px-2 py-1">
              {runnable.map((c) => <option key={c.key} value={c.key}>{c.key}</option>)}
            </select>
          </label>
          {form.connector === "offline_fixture" ? (
            <label className="col-span-2">Synthetic pack{" "}
              <input aria-label="Synthetic pack" value={form.fixture} onChange={(e) => setForm({ ...form, fixture: e.target.value })}
                className="rounded-md border border-border bg-background px-2 py-1" />
            </label>
          ) : (
            <>
              <label className="col-span-2">URLs (one per line)
                <textarea aria-label="URLs" value={form.urls} onChange={(e) => setForm({ ...form, urls: e.target.value })}
                  className="w-full rounded-md border border-border bg-background px-2 py-1" rows={3} />
              </label>
              <label>Allowlisted hosts{" "}
                <input aria-label="Allowlisted hosts" value={form.allowlist} onChange={(e) => setForm({ ...form, allowlist: e.target.value })}
                  className="rounded-md border border-border bg-background px-2 py-1" />
              </label>
              <label>Source type{" "}
                <select aria-label="Source type" value={form.source_type} onChange={(e) => setForm({ ...form, source_type: e.target.value })}
                  className="rounded-md border border-border bg-background px-2 py-1">
                  {(connectors.find((c) => c.key === form.connector)?.source_types ?? []).map((t) => <option key={t}>{t}</option>)}
                </select>
              </label>
            </>
          )}
          <label>Max items{" "}
            <input aria-label="Max items" type="number" min={1} max={50} value={form.max_items}
              onChange={(e) => setForm({ ...form, max_items: Number(e.target.value) })}
              className="w-20 rounded-md border border-border bg-background px-2 py-1" />
          </label>
          <label>Budget (USD){" "}
            <input aria-label="Budget" type="number" min={0} step={0.01} value={form.budget_usd}
              onChange={(e) => setForm({ ...form, budget_usd: Number(e.target.value) })}
              className="w-24 rounded-md border border-border bg-background px-2 py-1" />
          </label>
          <div className="col-span-2"><Button size="sm" type="submit" disabled={busy}>Run</Button></div>
        </form>
      </section>

      <section aria-labelledby="rs-runs" className="space-y-2">
        <h2 id="rs-runs" className="text-lg font-medium">Runs ({runs?.length ?? "…"})</h2>
        {runs && runs.length === 0 && <p className="text-sm text-muted-foreground">No research runs yet.</p>}
        <ul className="space-y-2">
          {runs?.map((r) => (
            <li key={r.id} className="border border-border/50 rounded-md p-3 text-sm" data-testid="research-run">
              <div className="flex justify-between gap-4">
                <div>
                  <span className="font-medium">{r.connector}</span> · {r.status} · {formatDateTime(r.created_at)} · cost {r.cost_usd} of {r.budget_usd} USD
                  <div className="text-xs text-muted-foreground">
                    {Object.entries(r.counts).map(([k, v]) => `${k.replace("_", " ")} ${v}`).join(" · ") || "nothing collected"}
                    {r.error ? ` · ${r.error}` : ""}
                  </div>
                </div>
                <Button size="sm" variant="ghost" onClick={() => setOpenLog(openLog === r.id ? null : r.id)}>
                  {openLog === r.id ? "Hide log" : "Log"}
                </Button>
              </div>
              {openLog === r.id && (
                <ol className="mt-2 text-xs text-muted-foreground list-decimal ml-5">
                  {r.log.map((e, i) => (
                    <li key={i}>{e.at} {e.event} {Object.entries(e).filter(([k, v]) => k !== "at" && k !== "event" && v != null)
                      .map(([k, v]) => `${k}=${String(v)}`).join(" ")}</li>
                  ))}
                </ol>
              )}
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="rs-src" className="space-y-2">
        <h2 id="rs-src" className="text-lg font-medium">Sources ({sources?.length ?? "…"})</h2>
        <p className="text-xs text-muted-foreground">Company website and catalogue content is a management claim; everything
          else is a third-party claim. Nothing collected here is a verified company fact.</p>
        {sources && sources.length > 0 && (
          <table className="w-full text-sm border border-border/50">
            <thead className="bg-secondary/30 text-left text-muted-foreground">
              <tr><th className="px-3 py-2">Source</th><th className="px-3 py-2">Provenance / quality</th><th className="px-3 py-2">Dates</th><th className="px-3 py-2">State</th><th className="px-3 py-2" /></tr>
            </thead>
            <tbody className="divide-y divide-border/50">
              {sources.map((s) => (
                <tr key={s.id} className={s.status !== "stored" || s.review?.action === "rejected" ? "opacity-70" : ""} data-testid="research-source">
                  <td className="px-3 py-2 align-top">
                    <div className="font-medium">{s.title ?? "(untitled)"}</div>
                    <div className="text-xs text-muted-foreground">{s.source_type} · {s.publisher ?? "publisher unknown"}{s.author ? ` · ${s.author}` : ""}</div>
                    {s.url && <div className="text-xs text-muted-foreground break-all">{s.url}</div>}
                    {s.data_status === "synthetic" && <div className="text-xs text-amber-700">synthetic test content</div>}
                    {s.conflicts.length > 0 && (
                      <ul className="mt-1 text-xs text-red-700" data-testid="research-conflict">
                        {s.conflicts.map((c, i) => (
                          <li key={i}>Conflict: {c.metric} {c.period} {c.value} vs {c.other_value} ({c.other_classification.replace("_", " ")})
                            {c.research_claim_disputed ? " · this claim is disputed" : ""}</li>
                        ))}
                      </ul>
                    )}
                  </td>
                  <td className="px-3 py-2 align-top text-xs">
                    <div>{s.provenance.replace("_", " ")}</div>
                    <div className={QUALITY_CLASS[s.quality]} title={s.quality_basis}>{s.quality} quality</div>
                    <div className="text-muted-foreground">{s.quality_basis}</div>
                  </td>
                  <td className="px-3 py-2 align-top text-xs whitespace-nowrap">
                    <div>published {s.published_at ?? "unknown"}</div>
                    <div>retrieved {formatDateTime(s.retrieved_at)}</div>
                    {s.stale && <div className="text-amber-700">stale</div>}
                  </td>
                  <td className="px-3 py-2 align-top text-xs">
                    <div>{s.status}{s.error ? ` (${s.error})` : ""}{s.duplicate_of ? " of an earlier source" : ""}</div>
                    <div>{s.claims} claims{s.claims_pending ? ` · ${s.claims_pending} pending` : ""}</div>
                    {s.document?.excluded && <div className="text-red-700">document excluded</div>}
                    {s.review && <div>review: {s.review.action} — {s.review.reason}</div>}
                  </td>
                  <td className="px-3 py-2 align-top text-right whitespace-nowrap space-x-1">
                    {s.status === "stored" && s.review?.action !== "rejected" && (
                      <>
                        <Button size="sm" variant="ghost" disabled={busy} onClick={() => review(s, "accepted")}>Accept</Button>
                        <Button size="sm" variant="outline" disabled={busy} onClick={() => review(s, "rejected")}>Reject</Button>
                      </>
                    )}
                    {s.status === "stored" && s.review && s.review.action !== "reopened" && (
                      <Button size="sm" variant="ghost" disabled={busy} onClick={() => review(s, "reopened")}>Reopen</Button>
                    )}
                    {s.claims_pending > 0 && (
                      <Button size="sm" variant="ghost" disabled={busy}
                        onClick={() => void act("Record claims", () => ResearchService.recordClaims(s.id))}>Record claims</Button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}
