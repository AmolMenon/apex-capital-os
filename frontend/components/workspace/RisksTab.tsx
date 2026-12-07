"use client";

import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "@/lib/apiClient";
import { Button } from "@/components/ui/button";
import { WorkspaceService, type Risk, type RiskRegister } from "@/services/workspace";

const CATEGORIES = ["financial", "unit_economics", "market", "competition", "consumer", "product", "team", "governance",
  "legal_regulatory", "operations", "valuation", "other"];
const IMPACT_CLASS: Record<string, string> = { critical: "text-red-700 font-semibold", high: "text-red-700", medium: "text-amber-700", low: "text-muted-foreground" };

/** Risk register: analyst risks and rule suggestions (from the engine, market, competitors and consumer evidence)
 * that an analyst adopts explicitly. Status changes need a reason when closing or accepting; nothing is deleted. */
export function RisksTab({ dealId }: { dealId: string }) {
  const [reg, setReg] = useState<RiskRegister | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({ title: "", category: "financial", likelihood: "medium", impact: "high", mitigation: "" });

  const load = useCallback(async () => {
    try {
      setReg(await WorkspaceService.risks(dealId));
    } catch (e) {
      setMsg(errorMessage(e, "Could not load the risk register."));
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

  const status = (r: Risk, next: string) => {
    let reason: string | undefined;
    if (next === "closed" || next === "accepted") {
      reason = window.prompt(`Why is "${r.title}" ${next}?`) ?? undefined;
      if (!reason) return;
    }
    void act("Status change", () => WorkspaceService.setRiskStatus(r.id, next, reason, r.version_no));
  };

  const mitigate = (r: Risk) => {
    const m = window.prompt(`Mitigation for "${r.title}"`, r.mitigation ?? "");
    if (m === null) return;
    void act("Mitigation", () => WorkspaceService.updateRisk(r.id, { mitigation: m, expected_version: r.version_no }));
  };

  const pending = reg?.suggestions.filter((s) => !s.adopted) ?? [];

  return (
    <div className="space-y-8">
      {msg && <p role="status" className="text-sm text-red-700">{msg}</p>}
      <section aria-labelledby="reg" className="space-y-3">
        <h2 id="reg" className="text-lg font-medium">Risk register</h2>
        {reg && (
          <p className="text-sm text-muted-foreground">
            {reg.summary.open} open · {reg.summary.critical_or_high_open} high or critical · {reg.summary.without_mitigation} without mitigation
          </p>
        )}
        {reg && reg.items.length === 0 && <p className="text-sm text-muted-foreground">No risks recorded.</p>}
        {reg && reg.items.length > 0 && (
          <table className="w-full text-sm border border-border/50">
            <thead className="bg-secondary/30 text-left text-muted-foreground">
              <tr><th className="px-3 py-2">Risk</th><th className="px-3 py-2">L / I</th><th className="px-3 py-2">Status</th><th className="px-3 py-2">Mitigation</th><th className="px-3 py-2" /></tr>
            </thead>
            <tbody className="divide-y divide-border/50">
              {reg.items.map((r) => (
                <tr key={r.id} className={r.status === "closed" ? "opacity-60" : ""}>
                  <td className="px-3 py-2">
                    <div className="font-medium">{r.title}</div>
                    <div className="text-xs text-muted-foreground">{r.category} · {r.origin.replace("_", " ")}{r.description ? ` · ${r.description}` : ""}</div>
                  </td>
                  <td className="px-3 py-2 whitespace-nowrap">{r.likelihood} / <span className={IMPACT_CLASS[r.impact]}>{r.impact}</span></td>
                  <td className="px-3 py-2">{r.status}{r.status_reason ? <div className="text-xs text-muted-foreground">{r.status_reason}</div> : null}</td>
                  <td className="px-3 py-2 text-xs">{r.mitigation ?? <span className="text-amber-700">none recorded</span>}</td>
                  <td className="px-3 py-2 text-right whitespace-nowrap space-x-1">
                    <Button size="sm" variant="ghost" disabled={busy} onClick={() => mitigate(r)}>Mitigation</Button>
                    <select aria-label={`Status of ${r.title}`} value={r.status} disabled={busy} onChange={(e) => status(r, e.target.value)}
                      className="rounded-md border border-border bg-background px-1 py-1 text-xs">
                      {["open", "mitigating", "accepted", "closed"].map((s) => <option key={s} value={s}>{s}</option>)}
                    </select>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section aria-labelledby="sugg" className="space-y-2">
        <h2 id="sugg" className="text-lg font-medium">Rule suggestions ({pending.length})</h2>
        <p className="text-xs text-muted-foreground">Computed from the evidence on each load; not part of the register until adopted.</p>
        <ul className="space-y-2">
          {pending.map((s) => (
            <li key={s.rule} className="border border-border/50 rounded-md p-3 text-sm flex justify-between gap-4">
              <div>
                <div className="font-medium">{s.title} <span className={`text-xs ${IMPACT_CLASS[s.impact]}`}>({s.likelihood} / {s.impact})</span></div>
                <div className="text-xs text-muted-foreground">{s.why}</div>
              </div>
              <Button size="sm" variant="outline" disabled={busy} onClick={() => void act("Adopt", () => WorkspaceService.adoptRisk(dealId, s.rule))}>Adopt</Button>
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="add" className="space-y-2">
        <h2 id="add" className="text-lg font-medium">Add a risk</h2>
        <form className="grid grid-cols-2 gap-2 max-w-2xl text-sm" onSubmit={(e) => {
          e.preventDefault();
          if (!form.title.trim()) return;
          const body = { ...form, mitigation: form.mitigation || undefined };
          void act("Add risk", () => WorkspaceService.addRisk(dealId, body)).then(() => setForm({ ...form, title: "", mitigation: "" }));
        }}>
          <label className="col-span-2">Title<input required value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} className="mt-1 w-full rounded-md border border-border bg-background px-2 py-1" /></label>
          <label>Category<select value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })} className="mt-1 w-full rounded-md border border-border bg-background px-2 py-1">{CATEGORIES.map((c) => <option key={c}>{c}</option>)}</select></label>
          <label>Likelihood<select value={form.likelihood} onChange={(e) => setForm({ ...form, likelihood: e.target.value })} className="mt-1 w-full rounded-md border border-border bg-background px-2 py-1">{["low", "medium", "high"].map((c) => <option key={c}>{c}</option>)}</select></label>
          <label>Impact<select value={form.impact} onChange={(e) => setForm({ ...form, impact: e.target.value })} className="mt-1 w-full rounded-md border border-border bg-background px-2 py-1">{["low", "medium", "high", "critical"].map((c) => <option key={c}>{c}</option>)}</select></label>
          <label>Mitigation (optional)<input value={form.mitigation} onChange={(e) => setForm({ ...form, mitigation: e.target.value })} className="mt-1 w-full rounded-md border border-border bg-background px-2 py-1" /></label>
          <div className="col-span-2"><Button size="sm" type="submit" disabled={busy}>Add risk</Button></div>
        </form>
      </section>
    </div>
  );
}
