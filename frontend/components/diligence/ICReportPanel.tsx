"use client";

import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "@/lib/apiClient";
import { MarkdownText } from "@/components/ui/MarkdownText";
import { ICReportService, type EvidenceItem, type ICReportView, type SectionView } from "@/services/icReports";

/** Fired after a new report version is created, so other panels (the review panel) can reload. */
export const IC_REPORT_CHANGED = "apex:ic-report-changed";

function Markdownish({ text, onCite }: { text: string; onCite: (id: string) => void }) {
  return <MarkdownText text={text} onCite={onCite} />;
}

export function ICReportPanel({ dealId }: { dealId: string }) {
  const [versions, setVersions] = useState<ICReportView[]>([]);
  const [report, setReport] = useState<ICReportView | null>(null);
  const [llm, setLlm] = useState<{ llm_available: boolean; note: string } | null>(null);
  const [evidence, setEvidence] = useState<EvidenceItem | null>(null);
  const [editing, setEditing] = useState<{ key: string; text: string } | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [v, s] = await Promise.all([ICReportService.versions(dealId), ICReportService.llmStatus()]);
      setVersions(v.items);
      setLlm(s);
      if (v.items[0]) setReport(await ICReportService.get(v.items[0].id));
    } catch (e) {
      setMsg(errorMessage(e, "Could not load IC reports."));
    }
  }, [dealId]);
  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  useEffect(() => {
    if (!report || report.status !== "generating") return;
    const t = setInterval(async () => {
      const r = await ICReportService.get(report.id);
      setReport(r);
      if (r.status !== "generating") load();
    }, 3000);
    return () => clearInterval(t);
  }, [report, load]);

  const generate = async (gen: "llm" | "evidence_only") => {
    setMsg(null);
    try {
      const r = await ICReportService.generate(dealId, gen);
      setReport(await ICReportService.get(r.id));
      load();
      window.dispatchEvent(new CustomEvent(IC_REPORT_CHANGED, { detail: { dealId } }));
    } catch (e) {
      setMsg(errorMessage(e, "Could not generate the report."));
    }
  };
  const cite = async (id: string) => {
    if (report) setEvidence(await ICReportService.evidence(report.id, id));
  };

  return (
    <section aria-labelledby="ic-report" className="space-y-3 border rounded p-4">
      <h3 id="ic-report" className="font-medium">Investment Committee report</h3>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <button className="rounded bg-black px-3 py-1 font-semibold text-white" onClick={() => generate("evidence_only")}>
          Generate IC Report (evidence-only, no model)
        </button>
        <button className="border rounded px-3 py-1" disabled={!llm?.llm_available} onClick={() => generate("llm")}
                title={llm?.llm_available ? llm?.note : "Unavailable: live model calls are not configured (they need the owner's approval)."}>
          Generate IC Report (LLM analysis)
        </button>
        {!llm?.llm_available && (
          <span className="text-xs text-gray-600" data-testid="llm-unavailable">
            Unavailable: live model calls are not configured and need the owner&apos;s approval. The evidence-only report needs no model.
          </span>
        )}
      </div>
      {msg && <p className="text-sm text-red-700">{msg}</p>}
      {versions.length > 0 && (
        <p className="text-xs">Versions: {versions.map((v) => (
          <button key={v.id} className={`mr-2 underline ${report?.id === v.id ? "font-semibold" : ""}`}
                  onClick={async () => setReport(await ICReportService.get(v.id))}>v{v.version} ({v.generator}, {v.status})</button>
        ))}</p>
      )}
      {report && (
        <div className="space-y-3">
          <div className="rounded border p-2 text-sm">
            <p className="font-semibold">Recommendation: {report.recommendation.label}</p>
            <ul className="list-disc pl-5 text-xs">{report.recommendation.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
            <p className="text-xs">Status {report.status} · sections {report.progress.done}/{report.progress.total} · evidence items{" "}
              {Object.entries(report.pack_counts ?? {}).map(([k, v]) => `${k} ${v}`).join(", ")}
              {report.consumer_data_status ? ` · consumer data: ${report.consumer_data_status.toUpperCase()}` : ""}</p>
            <div className="mt-1 flex gap-2">
              {(["pdf", "docx", "markdown"] as const).map((f) => (
                <button key={f} className="border rounded px-2 text-xs"
                        onClick={() => ICReportService.download(report.id, report.version, f).catch((e) => setMsg(errorMessage(e)))}>
                  Export {f.toUpperCase()}</button>
              ))}
            </div>
          </div>
          {report.sections.map((s: SectionView) => (
            <details key={s.key} className="rounded border p-2" open={s.key === "executive_summary" || s.key === "recommendation"}>
              <summary className="cursor-pointer text-sm">
                <b>{s.title}</b> — <span className={s.status === "failed" ? "text-red-700" : ""}>{s.status}</span>
                {s.version ? ` v${s.version}` : ""}{s.generator ? ` · ${s.generator}` : ""}
                {s.validation ? ` · ${s.validation.citations ?? 0} citations` : ""}
                {s.validation?.removed_blocks ? ` · ${s.validation.removed_blocks} unsupported blocks removed` : ""}
                {s.validation?.missing_subsections?.length ? ` · missing: ${s.validation.missing_subsections.length}` : ""}
              </summary>
              {s.error && <p className="text-sm font-semibold text-red-700">Generation failed: {s.error}</p>}
              {editing?.key === s.key ? (
                <div className="space-y-1">
                  <textarea className="h-64 w-full border p-1 font-mono text-xs" value={editing.text}
                            onChange={(e) => setEditing({ key: s.key, text: e.target.value })} />
                  <button className="border rounded px-2 text-xs" onClick={async () => {
                    await ICReportService.edit(report.id, s.key, editing.text);
                    setEditing(null);
                    setReport(await ICReportService.get(report.id));
                  }}>Save as new version</button>
                  <button className="ml-2 text-xs underline" onClick={() => setEditing(null)}>Cancel</button>
                </div>
              ) : (
                s.markdown && <Markdownish text={s.markdown} onCite={cite} />
              )}
              <div className="mt-1 flex gap-2 text-xs">
                <button className="underline" onClick={async () => setReport(await ICReportService.regenerate(report.id, s.key))}>Regenerate section</button>
                <button className="underline" onClick={() => setEditing({ key: s.key, text: s.markdown ?? "" })}>Edit</button>
              </div>
            </details>
          ))}
        </div>
      )}
      {evidence && (
        <div role="dialog" className="fixed bottom-4 right-4 z-50 max-w-lg rounded border bg-background text-foreground p-3 text-sm shadow-lg">
          <div className="flex justify-between"><b>Evidence {evidence.id}</b><button onClick={() => setEvidence(null)}>✕</button></div>
          <p>{evidence.text}</p>
          <p className="text-xs">Classification: <b>{evidence.classification}</b> · verification: {evidence.verification} · kind: {evidence.kind}</p>
          <ul className="mt-1 list-disc pl-5 text-xs">
            {evidence.sources.map((s, i) => (
              <li key={i}>{s.title ?? "source"} {s.location ? `— ${s.location}` : ""}{s.quote ? `: “${s.quote}”` : ""}
                {s.url ? <> <a className="underline" href={s.url} target="_blank" rel="noreferrer">open</a></> : null}</li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
