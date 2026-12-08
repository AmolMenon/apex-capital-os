"use client";

import { MarkdownText } from "@/components/ui/MarkdownText";
import { ConsumerDiscoveryPanel } from "@/components/diligence/ConsumerDiscoveryPanel";
import { ICReportPanel } from "@/components/diligence/ICReportPanel";
import { SpecialistsPanel } from "@/components/diligence/SpecialistsPanel";
import { useCallback, useEffect, useState } from "react";

import { apiRequest, errorMessage } from "@/lib/apiClient";
import {
  ConsumerBlock,
  DataRoomDocument,
  DealConsumerIntel,
  DiligenceService,
  Provenance,
  RunView,
} from "@/services/diligence";

const PROVENANCE: { value: Provenance; label: string }[] = [
  { value: "record", label: "Data-room record (statements, ledgers, contracts)" },
  { value: "third_party", label: "Third-party (auditor, market study, bank)" },
  { value: "company_narrative", label: "Company narrative (memos, bios)" },
  { value: "presentation", label: "Presentation (pitch deck, teaser)" },
];

const REC: Record<string, string> = {
  invest: "Invest",
  invest_with_conditions: "Invest, subject to conditions",
  further_diligence: "Further diligence required",
  pass: "Pass",
};

/** Pilot interface: data room, ten-stage diligence run, IC memo and consumer evidence for one deal. */
export function DiligenceWorkspace({ dealId }: { dealId: string }) {
  const [docs, setDocs] = useState<DataRoomDocument[]>([]);
  const [runs, setRuns] = useState<RunView[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [memos, setMemos] = useState<Record<string, string>>({});
  const [consumer, setConsumer] = useState<DealConsumerIntel | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [provenance, setProvenance] = useState<Provenance>("record");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    let cancelled = false;
    Promise.all([DiligenceService.documents(dealId), DiligenceService.runs(dealId), DiligenceService.consumer(dealId)])
      .then(([d, r, c]) => {
        if (cancelled) return;
        setDocs(d.items);
        setRuns(r);
        setConsumer(c);
        setSelected((cur) => cur ?? (r[0]?.id ?? null));
      })
      .catch((err) => !cancelled && setMessage(errorMessage(err, "Could not load diligence data.")));
    return () => {
      cancelled = true;
    };
  }, [dealId, tick]);

  const run = runs.find((r) => r.id === selected) ?? null;
  const active = run && (run.status === "queued" || run.status === "running");

  useEffect(() => {
    if (!active) return;
    const t = setInterval(reload, 4000);
    return () => clearInterval(t);
  }, [active, reload]);

  const succeededId = run && run.status === "succeeded" ? run.id : null;
  useEffect(() => {
    if (!succeededId) return;
    DiligenceService.memo(succeededId)
      .then((md) => setMemos((m) => ({ ...m, [succeededId]: md })))
      .catch((err) => setMessage(errorMessage(err)));
  }, [succeededId]);
  const memo = succeededId ? memos[succeededId] ?? "" : "";

  const upload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    setMessage(null);
    try {
      await DiligenceService.upload(dealId, file, provenance);
      setFile(null);
      setMessage(`Uploaded ${file.name}.`);
      reload();
    } catch (err) {
      setMessage(errorMessage(err, "Upload failed."));
    } finally {
      setBusy(false);
    }
  };

  const start = async () => {
    setBusy(true);
    setMessage(null);
    try {
      const r = await DiligenceService.startRun(dealId);
      setSelected(r.id);
      reload();
    } catch (err) {
      setMessage(errorMessage(err, "Could not start the diligence run."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section aria-labelledby="diligence" className="space-y-6">
      <h2 id="diligence" className="text-lg font-medium">Diligence workspace</h2>
      <p className="text-xs text-muted-foreground">
        Synthetic data only until real-data use is approved. Every statement in the memo is validated against cited
        source text; labels distinguish facts, management claims, inferences and consumer evidence.
      </p>
      {message && <p className="text-sm" role="status">{message}</p>}

      <div className="space-y-2">
        <h3 className="font-medium">Data room ({docs.length})</h3>
        <form onSubmit={upload} className="flex flex-wrap items-center gap-2 text-sm">
          <input type="file" aria-label="Document" accept=".pdf,.docx,.pptx,.xlsx"
                 onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          <select aria-label="Provenance" value={provenance} className="border rounded px-2 py-1"
                  onChange={(e) => setProvenance(e.target.value as Provenance)}>
            {PROVENANCE.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}
          </select>
          <button type="submit" disabled={!file || busy} className="border rounded px-3 py-1">Upload</button>
        </form>
        <table className="text-sm w-full">
          <thead><tr className="text-left"><th>File</th><th>Provenance</th><th>Version</th><th>Status</th></tr></thead>
          <tbody>
            {docs.map((d) => (
              <tr key={d.document_id}>
                <td>{d.filename}</td>
                <td>{d.provenance === "public_consumer" ? "Apex consumer evidence pack" : d.provenance ?? "inferred from name"}</td>
                <td>{d.latest?.version_no ?? "-"}</td>
                <td>{d.latest?.status ?? "-"}{d.latest?.error_code ? ` (${d.latest.error_code})` : ""}
                  {d.latest?.status === "ready" && d.filename.toLowerCase().endsWith(".xlsx") && (
                    <button className="ml-2 underline text-xs" onClick={async () => {
                      try {
                        const r = await apiRequest<{ summary: { facts: number; unresolved_labels: number } }>(
                          `/api/v2/decisions/${dealId}/finance/ingest`, { method: "POST", body: { document_id: d.document_id } });
                        setMessage(`Ingested ${d.filename}: ${r.summary.facts} facts, ${r.summary.unresolved_labels} unresolved labels.`);
                      } catch (err) { setMessage(errorMessage(err, "Financial ingestion failed.")); }
                    }}>Ingest financials</button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="space-y-2">
        <h3 className="font-medium">Diligence runs</h3>
        <button onClick={start} disabled={busy || docs.length === 0} className="border rounded px-3 py-1 text-sm">
          Run ten-stage diligence
        </button>
        <ul className="text-sm space-y-1">
          {runs.map((r) => (
            <li key={r.id}>
              <button className={r.id === selected ? "font-semibold underline" : "underline"} onClick={() => setSelected(r.id)}>
                {new Date(r.created_at).toLocaleString()} — {r.status}
                {r.recommendation ? ` — ${REC[r.recommendation] ?? r.recommendation}` : ""}
              </button>
            </li>
          ))}
        </ul>
        {run && (
          <table className="text-sm w-full">
            <thead><tr className="text-left"><th>Stage</th><th>Status</th><th>Validated output</th></tr></thead>
            <tbody>
              {run.stages.map((s) => (
                <tr key={s.stage}>
                  <td>{s.title}</td>
                  <td>{s.status}</td>
                  <td>{Object.entries(s.counts).map(([k, v]) => `${k} ${v}`).join(", ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {run?.error_code && <p className="text-sm text-red-600">Run error: {run.error_code}</p>}
      </div>

      {memo && (
        <div className="space-y-2">
          <h3 className="font-medium">Investment committee memo</h3>
          <article className="border rounded p-4 max-h-[70vh] overflow-auto" data-testid="diligence-memo"><MarkdownText text={memo} /></article>
        </div>
      )}

      {run && !active && <SpecialistsPanel key={run.id} runId={run.id} />}

      <ConsumerDiscoveryPanel dealId={dealId} />

      <ConsumerPanel data={consumer} />

      <ICReportPanel dealId={dealId} />
    </section>
  );
}

function Examples({ block }: { block: ConsumerBlock }) {
  return (
    <ul className="pl-5 list-disc">
      {block.examples.map((e) => (
        <li key={e.item_id}>
          &ldquo;{e.text}&rdquo; — {e.platform}
          {e.published_at ? `, ${e.published_at.slice(0, 10)}` : ""}{" "}
          {e.url && <a className="underline" href={e.url} target="_blank" rel="noreferrer noopener">source</a>}
        </li>
      ))}
    </ul>
  );
}

function ConsumerPanel({ data }: { data: DealConsumerIntel | null }) {
  if (!data) return null;
  if (!data.company || !data.insights) {
    return (
      <div className="space-y-1 text-sm">
        <h3 className="font-medium">Consumer intelligence</h3>
        <p className="text-muted-foreground">No consumer-intelligence company is linked to this deal.</p>
      </div>
    );
  }
  const ins = data.insights;
  const groups: [string, Record<string, ConsumerBlock>][] = [
    ["Complaints and pain points", ins.complaints],
    ["Competitor comparisons", ins.competitors],
    ["Campaign reactions", ins.campaigns],
    ["Product feedback", ins.products],
  ];
  return (
    <div className="space-y-3 text-sm">
      <h3 className="font-medium">Consumer intelligence: {data.company.name}</h3>
      <p className="text-xs text-muted-foreground">{ins.method}</p>
      <p>
        {ins.sample.analysed_items} analysed public items from {ins.sample.independent_authors} independent authors.
        Sentiment: {Object.entries(ins.sentiment.counts).map(([k, v]) => `${k} ${v}`).join(", ") || "none"}
        {ins.sentiment.net_sentiment !== null ? ` (net ${ins.sentiment.net_sentiment})` : ""}.
      </p>
      {ins.flags.map((f) => <p key={f} className="text-amber-700">Caveat: {f}</p>)}
      {groups.map(([title, blocks]) => (
        <div key={title}>
          <h4 className="font-medium">{title}</h4>
          {Object.keys(blocks).length === 0 && <p className="text-muted-foreground">None found.</p>}
          {Object.entries(blocks).map(([name, b]) => (
            <div key={name}>
              <p>{name}: {b.items} items, {b.independent_authors} authors</p>
              <Examples block={b} />
            </div>
          ))}
        </div>
      ))}
      {([["Purchase intent", ins.purchase_intent], ["Repurchase", ins.repurchase], ["Switching", ins.switching]] as
        [string, ConsumerBlock][]).map(([t, b]) => (
        <div key={t}>
          <h4 className="font-medium">{t}: {b.items} items</h4>
          <Examples block={b} />
        </div>
      ))}
      <p className="text-xs text-muted-foreground">Not yet built: {ins.not_yet_built.join("; ")}.</p>
    </div>
  );
}
