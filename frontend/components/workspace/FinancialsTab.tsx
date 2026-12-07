"use client";

import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "@/lib/apiClient";
import { Button } from "@/components/ui/button";
import { WorkspaceService, type Calculation, type RunView } from "@/services/workspace";

const SECTION_LABEL: Record<string, string> = {
  unit_economics: "Unit economics", revenue_quality: "Revenue quality", statement_checks: "Statement checks",
  cash: "Cash and runway", working_capital: "Working capital", cohorts: "Cohorts",
};

function fmt(v: unknown, unit: string | null, currency: string | null): string {
  if (v === null || v === undefined) return "unavailable";
  if (typeof v === "object") return Array.isArray(v) ? `${v.length} rows` : "table";
  const n = Number(v);
  if (Number.isNaN(n)) return String(v);
  if (unit === "ratio") return `${(n * 100).toFixed(1)}%`;
  if (unit === "months") return `${n.toFixed(1)} months`;
  if (unit === "multiple") return `${n.toFixed(2)}x`;
  const s = Math.abs(n) >= 1000 ? n.toLocaleString(undefined, { maximumFractionDigits: 0 }) : n.toLocaleString(undefined, { maximumFractionDigits: 2 });
  return unit === "currency" && currency ? `${s} ${currency}` : s;
}

/** Deterministic financial engine over the ingested facts. Every figure opens to its formula, inputs (with the
 * source cell of each input), assumptions and validation; nothing here is estimated by a model. */
export function FinancialsTab({ dealId }: { dealId: string }) {
  const [run, setRun] = useState<RunView | null | undefined>(undefined);
  const [detail, setDetail] = useState<Calculation | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setRun((await WorkspaceService.analysis(dealId)).run);
    } catch (e) {
      setMsg(errorMessage(e, "Could not load the financial analysis."));
    }
  }, [dealId]);
  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  const analyse = async () => {
    setBusy(true);
    setMsg(null);
    try {
      setRun(await WorkspaceService.runAnalysis(dealId));
    } catch (e) {
      setMsg(`Analysis failed: ${errorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const open = async (id: string) => {
    try {
      setDetail(await WorkspaceService.calculation(id));
    } catch (e) {
      setMsg(errorMessage(e));
    }
  };

  return (
    <section aria-labelledby="fin" className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 id="fin" className="text-lg font-medium">Financial analysis</h2>
        <Button size="sm" disabled={busy} onClick={() => void analyse()}>{run ? "Re-run analysis" : "Run analysis"}</Button>
      </div>
      {msg && <p role="status" className="text-sm text-muted-foreground">{msg}</p>}
      {run === null && (
        <p className="text-sm text-muted-foreground">
          No analysis yet. Ingest the company&apos;s financial workbooks from the Documents tab, then run the analysis.
        </p>
      )}
      {run && (
        <>
          <p className="text-xs text-muted-foreground">
            Run {run.id.slice(0, 8)} · {run.engine_version} · {new Date(run.created_at).toLocaleString()}
            {Array.isArray(run.summary?.conflicts) && (run.summary.conflicts as unknown[]).length > 0 &&
              ` · ${(run.summary.conflicts as unknown[]).length} conflicting reported figure(s)`}
          </p>
          {Object.entries(run.sections).map(([section, calcs]) => (
            <div key={section} className="space-y-1">
              <h3 className="text-sm font-medium">{SECTION_LABEL[section] ?? section}</h3>
              <table className="w-full text-sm border border-border/50">
                <tbody className="divide-y divide-border/50">
                  {calcs.map((c) => (
                    <tr key={c.id} className={c.validation.status === "warning" ? "bg-amber-50 dark:bg-amber-950/30" : ""}>
                      <td className="px-3 py-1.5">{c.metric}</td>
                      <td className="px-3 py-1.5 text-muted-foreground">{c.period ?? ""}</td>
                      <td className="px-3 py-1.5 text-right tabular-nums">{fmt(c.value, c.unit, c.currency)}</td>
                      <td className="px-3 py-1.5 text-xs">{c.validation.status}</td>
                      <td className="px-3 py-1.5 text-right"><Button size="sm" variant="link" onClick={() => void open(c.id)}>Provenance</Button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
        </>
      )}
      {detail && (
        <div role="dialog" aria-label="Calculation provenance" className="border border-border rounded-md p-4 space-y-2 text-sm">
          <div className="flex justify-between">
            <strong>{detail.metric} {detail.period ?? ""}</strong>
            <Button size="sm" variant="ghost" onClick={() => setDetail(null)}>Close</Button>
          </div>
          <p><span className="text-muted-foreground">Result:</span> {fmt(detail.value, detail.unit, detail.currency)}</p>
          <p><span className="text-muted-foreground">Formula ({detail.formula_version}):</span> <code>{detail.formula}</code></p>
          {detail.validation.issues.length > 0 && <p className="text-amber-700">Validation: {detail.validation.issues.join("; ")}</p>}
          <div>
            <span className="text-muted-foreground">Inputs:</span>
            <ul className="list-disc pl-5">
              {(detail.inputs ?? []).map((i, k) => (
                <li key={k}>
                  {i.name} = {String(i.value ?? "—")}
                  {i.source && <span className="text-xs text-muted-foreground"> — {String(i.source.document ?? i.source.source ?? i.source.type ?? "")}{i.source.location ? ` ${String(i.source.location)}` : ""}</span>}
                </li>
              ))}
            </ul>
          </div>
          {(detail.assumptions ?? []).length > 0 && <p className="text-xs"><span className="text-muted-foreground">Assumptions:</span> {JSON.stringify(detail.assumptions)}</p>}
        </div>
      )}
    </section>
  );
}
