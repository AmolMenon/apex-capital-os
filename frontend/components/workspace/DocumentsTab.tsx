"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { errorMessage } from "@/lib/apiClient";
import { Button } from "@/components/ui/button";
import { WorkspaceService, type DocRef, type DocumentRow } from "@/services/workspace";

const DOC_TYPES: [string, string][] = [
  ["audited_financials", "Audited financials"], ["management_accounts", "Management accounts"],
  ["financial_model", "Financial model"], ["cap_table", "Cap table"], ["pitch_deck", "Pitch deck"],
  ["legal_agreement", "Legal agreement"], ["customer_data", "Customer data"], ["bank_statement", "Bank statement"],
  ["tax_compliance", "Tax / compliance"], ["market_research", "Market research"], ["operations", "Operations"],
  ["team_hr", "Team / HR"], ["other", "Other"],
];

type Dups = Awaited<ReturnType<typeof WorkspaceService.duplicates>>;

const names = (docs: DocRef[]) => docs.map((d) => `${d.filename} v${d.version_no}`).join(" ↔ ");

/** Data room (v2): versioned documents with processing status, type classification (rules, analyst override)
 * and exact / near-duplicate detection. Spreadsheets can be sent to financial ingestion from here. */
export function DocumentsTab({ dealId }: { dealId: string }) {
  const [docs, setDocs] = useState<DocumentRow[] | null>(null);
  const [dups, setDups] = useState<Dups | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [override, setOverride] = useState<{ id: string; type: string; reason: string } | null>(null);
  const file = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    try {
      const [d, x] = await Promise.all([WorkspaceService.documents(dealId), WorkspaceService.duplicates(dealId)]);
      setDocs(d.items);
      setDups(x);
    } catch (e) {
      setMsg(errorMessage(e, "Could not load documents."));
    }
  }, [dealId]);
  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  const run = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(true);
    setMsg(null);
    try {
      await fn();
      setMsg(`${label}: done.`);
      await load();
    } catch (e) {
      setMsg(`${label} failed: ${errorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-labelledby="dr" className="space-y-4">
      <div className="flex items-center justify-between">
        <h2 id="dr" className="text-lg font-medium">Data room ({docs?.length ?? "…"})</h2>
        <input ref={file} type="file" className="hidden" aria-label="Upload to data room"
          accept=".pdf,.docx,.pptx,.xlsx,.csv,.txt,.md"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) void run(`Upload ${f.name}`, () => WorkspaceService.uploadDocument(dealId, f));
            e.target.value = "";
          }} />
        <Button size="sm" variant="outline" disabled={busy} onClick={() => file.current?.click()}>Upload document</Button>
      </div>
      {msg && <p role="status" className="text-sm text-muted-foreground">{msg}</p>}
      {docs && docs.length === 0 && <p className="text-sm text-muted-foreground">No documents yet (PDF, DOCX, PPTX, XLSX, CSV, TXT, MD).</p>}
      {docs && docs.length > 0 && (
        <table className="w-full text-sm border border-border/50">
          <thead className="bg-secondary/30 text-left text-muted-foreground">
            <tr><th className="px-3 py-2">Document</th><th className="px-3 py-2">Status</th><th className="px-3 py-2">Type</th><th className="px-3 py-2" /></tr>
          </thead>
          <tbody className="divide-y divide-border/50">
            {docs.map((d) => (
              <tr key={d.document_id}>
                <td className="px-3 py-2">
                  <div className="font-medium">{d.filename}</div>
                  <div className="text-xs text-muted-foreground">v{d.latest?.version_no ?? "—"} · {d.latest?.format ?? "?"} · {d.provenance ?? "provenance not set"}</div>
                  {d.exclusion?.excluded && (
                    <div className="text-xs text-red-700" data-testid="doc-excluded">Excluded from analysis: {d.exclusion.reason}</div>
                  )}
                </td>
                <td className="px-3 py-2">{d.latest?.status ?? "—"}{d.latest?.error_code ? ` (${d.latest.error_code})` : ""}</td>
                <td className="px-3 py-2">
                  {d.classification ? (
                    <span>{d.classification.label} <span className="text-xs text-muted-foreground">({d.classification.method}{d.classification.confidence ? `, ${d.classification.confidence}` : ""})</span></span>
                  ) : <span className="text-muted-foreground">unclassified</span>}
                </td>
                <td className="px-3 py-2 text-right space-x-2 whitespace-nowrap">
                  <Button size="sm" variant="ghost" disabled={busy}
                    onClick={() => setOverride({ id: d.document_id, type: d.classification?.doc_type ?? "other", reason: "" })}>Reclassify</Button>
                  <Button size="sm" variant="ghost" disabled={busy} onClick={() => {
                    const excluded = !d.exclusion?.excluded;
                    const reason = window.prompt(excluded ? `Why exclude ${d.filename} from search, finance and later diligence runs?`
                      : `Why restore ${d.filename}?`);
                    if (!reason || reason.trim().length < 5) return;
                    void run(excluded ? `Exclude ${d.filename}` : `Restore ${d.filename}`,
                      () => WorkspaceService.setExcluded(d.document_id, excluded, reason.trim()));
                  }}>{d.exclusion?.excluded ? "Restore" : "Exclude"}</Button>
                  {d.latest?.status === "ready" && d.latest.format === "xlsx" && (
                    <Button size="sm" variant="outline" disabled={busy}
                      onClick={() => void run(`Financial ingestion of ${d.filename}`, () => WorkspaceService.ingestFinancials(dealId, d.document_id))}>
                      Ingest financials
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {override && (
        <form className="flex flex-wrap items-end gap-2 border border-border/50 p-3 rounded-md"
          onSubmit={(e) => {
            e.preventDefault();
            const o = override;
            setOverride(null);
            void run("Reclassification", () => WorkspaceService.classify(o.id, o.type, o.reason));
          }}>
          <label className="text-sm">Type{" "}
            <select value={override.type} onChange={(e) => setOverride({ ...override, type: e.target.value })}
              className="ml-1 rounded-md border border-border bg-background px-2 py-1 text-sm">
              {DOC_TYPES.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
            </select>
          </label>
          <label className="text-sm flex-1">Reason{" "}
            <input required value={override.reason} onChange={(e) => setOverride({ ...override, reason: e.target.value })}
              className="ml-1 w-full rounded-md border border-border bg-background px-2 py-1 text-sm" />
          </label>
          <Button size="sm" type="submit">Save</Button>
          <Button size="sm" variant="ghost" type="button" onClick={() => setOverride(null)}>Cancel</Button>
        </form>
      )}
      <div className="space-y-1">
        <h3 className="text-sm font-medium">Duplicates</h3>
        {dups && dups.exact.length === 0 && dups.near.length === 0 && <p className="text-sm text-muted-foreground">No duplicate or overlapping documents found.</p>}
        <ul className="text-sm list-disc pl-5">
          {dups?.exact.map((g) => <li key={g.content_sha256}>Identical content: {names(g.documents)}</li>)}
          {dups?.near.map((n, i) => (
            <li key={i}>{n.kind === "near_duplicate" ? "Near duplicate" : "Overlapping"} ({Math.round(n.similarity * 100)}% of segments, {n.shared_segments} shared): {names(n.documents)}</li>
          ))}
        </ul>
      </div>
    </section>
  );
}
