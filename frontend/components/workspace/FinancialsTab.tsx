"use client";

import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "@/lib/apiClient";
import { Button } from "@/components/ui/button";
import { WorkspaceService, type Calculation, type FinFactRow, type FinPolicy, type RunView } from "@/services/workspace";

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

interface TaxDoc { documentId: string; filename: string; periods: string[]; attested: boolean }

/** Workbooks whose revenue does not state its GST treatment (blocked), or whose treatment the analyst attested. */
function taxDocs(facts: FinFactRow[], policy: FinPolicy | null): TaxDoc[] {
  const attestations = policy?.body.tax_attestations ?? {};
  const out = new Map<string, TaxDoc>();
  for (const f of facts) {
    const id = f.source.document_id;
    if (!id) continue;
    const blocked = f.missing.includes("tax_treatment");
    const attested = id in attestations || f.flags.includes("TAX_ATTESTED");
    if (!blocked && !attested) continue;
    const doc = out.get(id) ?? { documentId: id, filename: f.source.document ?? id, periods: [], attested };
    if (f.period.label && !doc.periods.includes(f.period.label)) doc.periods.push(f.period.label);
    doc.attested = id in attestations;
    out.set(id, doc);
  }
  return [...out.values()];
}

/** Deterministic financial engine over the ingested facts. Every figure opens to its formula, inputs (with the
 * source cell of each input), assumptions and validation; nothing here is estimated by a model. */
export function FinancialsTab({ dealId }: { dealId: string }) {
  const [run, setRun] = useState<RunView | null | undefined>(undefined);
  const [detail, setDetail] = useState<Calculation | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [docs, setDocs] = useState<TaxDoc[]>([]);
  const [reasons, setReasons] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    try {
      setRun((await WorkspaceService.analysis(dealId)).run);
      const [facts, policy] = await Promise.all([WorkspaceService.revenueFacts(dealId), WorkspaceService.financePolicy(dealId)]);
      setDocs(taxDocs(facts.items, policy));
    } catch (e) {
      setMsg(errorMessage(e, "Could not load the financial analysis."));
    }
  }, [dealId]);

  /** Attest (or withdraw) for one workbook, re-ingest it so the attestation applies, and re-run the analysis. */
  const attest = async (doc: TaxDoc, treatment: "excl_gst" | null) => {
    const reason = (reasons[doc.documentId] ?? "").trim();
    if (reason.length < 3) {
      setMsg("State the reason (for example, where the GST treatment is confirmed) before saving.");
      return;
    }
    setBusy(true);
    setMsg(null);
    try {
      await WorkspaceService.attestTax(dealId, doc.documentId, treatment, reason);
      await WorkspaceService.ingestFinancials(dealId, doc.documentId);
      setRun(await WorkspaceService.runAnalysis(dealId));
      const [facts, policy] = await Promise.all([WorkspaceService.revenueFacts(dealId), WorkspaceService.financePolicy(dealId)]);
      setDocs(taxDocs(facts.items, policy));
      setReasons((r) => ({ ...r, [doc.documentId]: "" }));
      setMsg(treatment ? `Attestation recorded for ${doc.filename}; the workbook was re-ingested and the analysis re-run.`
        : `Attestation withdrawn for ${doc.filename}; its revenue is unavailable again.`);
    } catch (e) {
      setMsg(`Could not save the attestation: ${errorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };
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
      {docs.length > 0 && (
        <div aria-labelledby="gst" className="border border-border rounded-md p-3 space-y-2 text-sm">
          <h3 id="gst" className="font-medium">Revenue GST treatment</h3>
          <p className="text-xs text-muted-foreground">
            Revenue whose source does not say whether it includes GST cannot be used: growth, margins and contribution
            margins stay unavailable. If you have confirmed that a workbook states revenue <em>net of</em> GST (or of
            indirect taxes), attest it with the reason. Revenue that includes GST must not be attested.
          </p>
          {docs.map((doc) => (
            <div key={doc.documentId} className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{doc.filename}</span>
              <span className="text-xs text-muted-foreground">{doc.periods.join(", ")}</span>
              <span className={doc.attested ? "text-xs text-emerald-700" : "text-xs text-amber-700"}>
                {doc.attested ? "attested net of GST" : "GST treatment not stated"}
              </span>
              <input aria-label={`Reason for ${doc.filename}`} className="border border-border rounded px-2 py-1 text-xs flex-1 min-w-48 bg-transparent"
                placeholder={doc.attested ? "Reason for withdrawing" : "Reason (where the treatment is confirmed)"}
                value={reasons[doc.documentId] ?? ""}
                onChange={(e) => setReasons((r) => ({ ...r, [doc.documentId]: e.target.value }))} />
              {doc.attested
                ? <Button size="sm" variant="outline" disabled={busy} onClick={() => void attest(doc, null)}>Withdraw</Button>
                : <Button size="sm" disabled={busy} onClick={() => void attest(doc, "excl_gst")}>Attest: stated net of GST</Button>}
            </div>
          ))}
        </div>
      )}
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
                      <td className="px-3 py-1.5 text-xs">
                        {c.validation.status}
                        {c.validation.status === "unavailable" && c.validation.issues.length > 0 &&
                          <span className="block text-muted-foreground">{c.validation.issues.join("; ")}</span>}
                      </td>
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
