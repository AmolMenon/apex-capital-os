"use client";

import { useCallback, useEffect, useState } from "react";

import { errorMessage } from "@/lib/apiClient";
import {
  type ReviewAction,
  type ReviewPoint,
  type SpecialistReport,
  type SpecialistSummary,
  specialistsApi,
} from "@/services/specialists";

const GRADE_CLASS: Record<string, string> = {
  high: "text-emerald-700", medium: "text-amber-700", low: "text-orange-700", none: "text-muted-foreground",
};
const SEVERITY_CLASS: Record<string, string> = {
  critical: "text-red-700", high: "text-amber-700", medium: "text-muted-foreground",
};

/** M6: the five specialist reports of one diligence run, their cited items and their review points. */
export function SpecialistsPanel({ runId }: { runId: string }) {
  const [list, setList] = useState<SpecialistSummary[] | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [report, setReport] = useState<SpecialistReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadList = useCallback(async () => {
    try {
      setList((await specialistsApi.list(runId)).items);
      setError(null);
    } catch (err) {
      setError(errorMessage(err, "Could not load the specialist reports."));
    }
  }, [runId]);

  useEffect(() => { void Promise.resolve().then(loadList); }, [loadList]);   // remounted per run (keyed by the caller)

  const show = async (key: string) => {
    if (open === key) { setOpen(null); setReport(null); return; }
    try {
      setReport(await specialistsApi.get(runId, key));
      setOpen(key);
      setError(null);
    } catch (err) {
      setError(errorMessage(err, "Could not load the report."));
    }
  };

  const onChanged = async (rep: SpecialistReport) => {
    setReport(rep);
    await loadList();
  };

  return (
    <div className="space-y-3" data-testid="specialists">
      <h3 className="font-medium">Specialist reports</h3>
      <p className="text-xs text-muted-foreground">
        Built from this run&apos;s validated stages. Every item carries a confidence grade with its reason; review points
        are resolved, accepted or reopened with a recorded reason. The Investment Analyst synthesises the other four and
        inherits their critical points, which are resolved where they were raised.
      </p>
      {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
      {list === null && !error && <p className="text-sm text-muted-foreground">Loading specialist reports…</p>}
      {list && (
        <table className="w-full text-sm">
          <thead className="text-left text-xs text-muted-foreground">
            <tr><th>Specialist</th><th>Status</th><th>Confidence</th><th>Items</th><th>Open points</th><th /></tr>
          </thead>
          <tbody>
            {list.map((s) => (
              <tr key={s.specialist} className="border-t" data-testid={`specialist-${s.specialist}`}>
                <td className="py-1">{s.title}</td>
                <td>{s.status}</td>
                <td className={GRADE_CLASS[s.overall_confidence]}>{s.overall_confidence}</td>
                <td>{s.items}</td>
                <td>
                  {s.open_review_points}
                  {s.critical_open > 0 && <span className="text-red-700"> ({s.critical_open} critical)</span>}
                </td>
                <td>
                  <button className="underline" onClick={() => void show(s.specialist)}>
                    {open === s.specialist ? "Hide" : "Open"}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {report && open && <ReportView runId={runId} report={report} onChanged={onChanged} />}
    </div>
  );
}

function ReportView({ runId, report, onChanged }: {
  runId: string; report: SpecialistReport; onChanged: (r: SpecialistReport) => Promise<void>;
}) {
  return (
    <article className="border rounded p-4 space-y-4 text-sm" data-testid="specialist-report">
      <header className="space-y-1">
        <h4 className="font-semibold">{report.title}</h4>
        <p>{report.summary}</p>
        <p className="text-xs text-muted-foreground">
          Status {report.status}; overall confidence {report.overall_confidence}; stages used{" "}
          {report.stages_used.join(", ") || "none"}
          {report.missing_stages.length > 0 && `; missing ${report.missing_stages.join(", ")}`}.
        </p>
      </header>

      {report.inputs.length > 0 && (
        <div>
          <h5 className="font-medium">Inputs synthesised</h5>
          <ul className="pl-5 list-disc">
            {report.inputs.map((i) => (
              <li key={i.specialist}>
                {i.specialist}: {i.status}, confidence {i.overall_confidence}, {i.open_review_points} open points
                ({i.critical_review_points} critical)
              </li>
            ))}
          </ul>
        </div>
      )}

      <div>
        <h5 className="font-medium">Review points ({report.review_points.length})</h5>
        {report.review_points.length === 0 && <p className="text-muted-foreground">None raised.</p>}
        <ul className="space-y-2">
          {report.review_points.map((p) => (
            <PointRow key={p.key} runId={runId} specialist={report.specialist} point={p} onChanged={onChanged} />
          ))}
        </ul>
      </div>

      <div>
        <h5 className="font-medium">Items ({report.items.length})</h5>
        {report.items.length === 0 && <p className="text-muted-foreground">No items: the inputs this specialist needs are not available.</p>}
        <ul className="space-y-2 max-h-[60vh] overflow-auto pr-2" data-testid="specialist-items">
          {report.items.map((it) => (
            <li key={it.id} className="border-t pt-2" data-testid="specialist-item">
              <p>
                <span className="text-xs text-muted-foreground">{it.kind} · {it.basis} · </span>
                <span className={GRADE_CLASS[it.confidence]}>{it.confidence}</span> — {it.text}
              </p>
              <p className="text-xs text-muted-foreground">Confidence: {it.confidence_reason}</p>
              {it.citations.map((c, i) => (
                <blockquote key={i} className="text-xs border-l-2 pl-2 my-1">
                  &ldquo;{c.quote}&rdquo; — {c.filename ?? `segment ${c.segment_id}`}
                  {c.anchor_label ? `, ${c.anchor_label}` : ""}
                </blockquote>
              ))}
              {it.citations.length === 0 && it.derived_from.length > 0 && (
                <p className="text-xs text-muted-foreground">Derived from {it.derived_from.join(", ")}</p>
              )}
            </li>
          ))}
        </ul>
      </div>

      <details>
        <summary className="cursor-pointer text-xs">Build log ({report.log.length} steps)</summary>
        <ul className="text-xs font-mono">
          {report.log.map((l, i) => <li key={i}>{l.step} {JSON.stringify(l.detail)}</li>)}
        </ul>
      </details>
    </article>
  );
}

function PointRow({ runId, specialist, point, onChanged }: {
  runId: string; specialist: string; point: ReviewPoint; onChanged: (r: SpecialistReport) => Promise<void>;
}) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inherited = Boolean(point.inherited_from);
  const actions: ReviewAction[] = point.state === "open" ? ["resolved", "accepted"] : ["reopened"];
  const label: Record<ReviewAction, string> = { resolved: "Resolve", accepted: "Accept risk", reopened: "Reopen" };

  const act = async (action: ReviewAction) => {
    setBusy(true);
    try {
      await onChanged(await specialistsApi.act(runId, specialist, point.key, action, reason.trim()));
      setReason("");
      setError(null);
    } catch (err) {
      setError(errorMessage(err, "Could not record the review action."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <li className="border rounded p-2 space-y-1" data-testid="review-point">
      <p>
        <span className={SEVERITY_CLASS[point.severity]}>{point.severity}</span>{" "}
        <span className="text-xs text-muted-foreground">{point.rule}</span> — {point.reason}
      </p>
      <p className="text-xs" data-testid="review-point-state">
        State: {point.state}{point.state_reason ? ` (${point.state_reason})` : ""}
        {inherited && ` · raised by the ${point.inherited_from} specialist`}
      </p>
      {inherited ? (
        <p className="text-xs text-muted-foreground">Resolve this point in the {point.inherited_from} report.</p>
      ) : (
        <div className="flex flex-wrap gap-2 items-center">
          <input
            aria-label={`Reason for ${point.key}`}
            className="border rounded px-2 py-1 text-xs flex-1 min-w-[16rem]"
            placeholder="Reason (required, at least 5 characters)"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
          {actions.map((a) => (
            <button key={a} className="underline text-xs disabled:opacity-50" disabled={busy || reason.trim().length < 5}
              onClick={() => void act(a)}>
              {label[a]}
            </button>
          ))}
        </div>
      )}
      {error && <p role="alert" className="text-xs text-red-600">{error}</p>}
    </li>
  );
}
