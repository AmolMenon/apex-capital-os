"use client";

import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "@/lib/apiClient";
import { Button } from "@/components/ui/button";
import { WorkspaceService, type Calculation, type Competitor, type RunView } from "@/services/workspace";

type Landscape = Awaited<ReturnType<typeof WorkspaceService.competitors>>;
type Sizing = Awaited<ReturnType<typeof WorkspaceService.marketSizing>>;

const money = (v: unknown, cur: string | null) =>
  v === null || v === undefined || typeof v === "object" ? "—" : `${Number(v).toLocaleString(undefined, { maximumFractionDigits: 0 })}${cur ? ` ${cur}` : ""}`;

function SizingResult({ run }: { run: RunView }) {
  const calcs: Calculation[] = run.sections.market ?? [];
  const pick = (m: string) => calcs.find((c) => c.metric === m);
  return (
    <div className="space-y-2 text-sm">
      <dl className="grid grid-cols-3 gap-3">
        {(["tam_bottom_up", "sam", "som"] as const).map((k) => {
          const c = pick(k);
          return (
            <div key={k} className="border border-border/50 rounded-md p-3">
              <dt className="text-xs text-muted-foreground">{k === "tam_bottom_up" ? "TAM (bottom-up)" : k.toUpperCase()}</dt>
              <dd className="font-medium tabular-nums">{c ? money(c.value, c.currency) : "not computed"}</dd>
              {c && <dd className="text-xs text-muted-foreground">{c.formula}</dd>}
            </div>
          );
        })}
      </dl>
      <ul className="list-disc pl-5">
        {calcs.filter((c) => c.validation.status !== "valid").map((c) => (
          <li key={c.id} className="text-amber-700">{c.metric}: {c.validation.issues.join("; ")}</li>
        ))}
      </ul>
    </div>
  );
}

/** Market sizing (sourced bottom-up model; claims challenged against it) and the competitor register. */
export function MarketTab({ dealId }: { dealId: string }) {
  const [land, setLand] = useState<Landscape | null>(null);
  const [sizing, setSizing] = useState<Sizing | null>(null);
  const [draft, setDraft] = useState("");
  const [name, setName] = useState("");
  const [direct, setDirect] = useState(true);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [l, s] = await Promise.all([WorkspaceService.competitors(dealId), WorkspaceService.marketSizing(dealId)]);
      setLand(l);
      setSizing(s);
      if (s.model) setDraft(JSON.stringify(s.model.inputs, null, 2));
    } catch (e) {
      setMsg(errorMessage(e, "Could not load market intelligence."));
    }
  }, [dealId]);
  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  const act = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(true);
    setMsg(null);
    try {
      await fn();
      await load();
      setMsg(`${label}: saved.`);
    } catch (e) {
      setMsg(`${label} failed: ${errorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const saveSizing = () => {
    let inputs: Record<string, unknown>;
    try {
      inputs = JSON.parse(draft);
    } catch {
      setMsg("Market-sizing inputs must be valid JSON.");
      return;
    }
    void act("Market sizing", () => WorkspaceService.saveMarketSizing(dealId, inputs));
  };

  return (
    <div className="space-y-8">
      {msg && <p role="status" className="text-sm text-muted-foreground">{msg}</p>}
      <section aria-labelledby="ms" className="space-y-3">
        <h2 id="ms" className="text-lg font-medium">Market sizing</h2>
        {sizing?.run ? <SizingResult run={sizing.run} /> : (
          <p className="text-sm text-muted-foreground">
            No independent market estimate yet. Market size claims in the materials remain unchallenged.
          </p>
        )}
        {sizing && sizing.claims_on_record.length > 0 && (
          <p className="text-xs text-muted-foreground">{sizing.claims_on_record.length} market-size claim(s) on record from diligence; add them under &quot;claims&quot; to test them.</p>
        )}
        <details className="text-sm">
          <summary className="cursor-pointer">Edit bottom-up inputs (segments, serviceable filters, obtainable share, claims)</summary>
          <textarea aria-label="Market-sizing inputs (JSON)" value={draft} onChange={(e) => setDraft(e.target.value)} rows={14}
            className="mt-2 w-full font-mono text-xs rounded-md border border-border bg-background p-2"
            placeholder='{"currency": "INR", "year": 2026, "segments": [{"name": "…", "units": {"value": 0, "source": "…", "basis": "third_party"}, "addressable_share": …, "purchases_per_year": …, "average_price": …}]}' />
          <Button size="sm" className="mt-2" disabled={busy || !draft.trim()} onClick={saveSizing}>Compute and save version</Button>
        </details>
      </section>

      <section aria-labelledby="comp" className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 id="comp" className="text-lg font-medium">Competitors ({land?.summary.active ?? "…"} active, {land?.summary.direct ?? 0} direct)</h2>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => void act("Import from diligence", () => WorkspaceService.importCompetitors(dealId))}>
            Import from diligence
          </Button>
        </div>
        {land && land.gaps.length > 0 && <ul className="text-sm text-amber-700 list-disc pl-5">{land.gaps.map((g) => <li key={g}>{g}</li>)}</ul>}
        {land && land.items.length > 0 && (
          <table className="w-full text-sm border border-border/50">
            <thead className="bg-secondary/30 text-left text-muted-foreground">
              <tr><th className="px-3 py-2">Name</th><th className="px-3 py-2">Type</th><th className="px-3 py-2">Tier</th><th className="px-3 py-2">Channels</th><th className="px-3 py-2">Funding</th><th className="px-3 py-2">Basis</th></tr>
            </thead>
            <tbody className="divide-y divide-border/50">
              {land.items.map((c: Competitor) => (
                <tr key={c.id}>
                  <td className="px-3 py-2"><div className="font-medium">{c.name}</div><div className="text-xs text-muted-foreground">{c.positioning ?? ""}</div></td>
                  <td className="px-3 py-2">{c.is_direct ? "direct" : "indirect"}</td>
                  <td className="px-3 py-2">{c.price_tier ?? "—"}</td>
                  <td className="px-3 py-2">{c.channels.join(", ") || "—"}</td>
                  <td className="px-3 py-2 tabular-nums">{c.total_funding ? money(c.total_funding, c.currency) : "—"}</td>
                  <td className="px-3 py-2">{c.basis}{c.evidenced ? "" : " (no source)"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <form className="flex items-end gap-2" onSubmit={(e) => {
          e.preventDefault();
          const n = name.trim();
          if (!n) return;
          setName("");
          void act(`Competitor ${n}`, () => WorkspaceService.addCompetitor(dealId, { name: n, is_direct: direct }));
        }}>
          <label className="text-sm flex-1">Add competitor
            <input required value={name} onChange={(e) => setName(e.target.value)} className="mt-1 w-full rounded-md border border-border bg-background px-2 py-1 text-sm" />
          </label>
          <label className="text-sm flex items-center gap-1"><input type="checkbox" checked={direct} onChange={(e) => setDirect(e.target.checked)} /> direct</label>
          <Button size="sm" type="submit" disabled={busy}>Add</Button>
        </form>
      </section>
    </div>
  );
}
