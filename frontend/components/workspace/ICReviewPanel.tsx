"use client";

import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "@/lib/apiClient";
import { Button } from "@/components/ui/button";
import { IC_REPORT_CHANGED } from "@/components/diligence/ICReportPanel";
import { ICReportService } from "@/services/icReports";
import { WorkspaceService, type ReviewAction, type ReviewView } from "@/services/workspace";

const DECISIONS: [string, string][] = [
  ["invest", "Invest"], ["invest_with_conditions", "Invest subject to conditions"],
  ["further_diligence", "Further diligence required"], ["pass", "Pass"],
];
const LABEL = Object.fromEntries(DECISIONS);

/** Review and decision on the latest IC report version: submit, request changes, approve / reject (Partner or Admin,
 * not the submitter) and record the decision. A decision that differs from the rules-based recommendation is shown
 * as an override with its rationale. The server enforces every rule; this panel only offers the next steps. */
export function ICReviewPanel({ dealId }: { dealId: string }) {
  const [view, setView] = useState<ReviewView | null>(null);
  const [none, setNone] = useState(false);
  const [rationale, setRationale] = useState("");
  const [decision, setDecision] = useState("further_diligence");
  const [conditions, setConditions] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const v = await ICReportService.versions(dealId);
      const latest = v.items[0];
      if (!latest) {
        setNone(true);
        return;
      }
      setNone(false);
      setView(await WorkspaceService.review(latest.id));
    } catch (e) {
      setMsg(errorMessage(e, "Could not load the review state."));
    }
  }, [dealId]);
  useEffect(() => { void Promise.resolve().then(load); }, [load]);
  useEffect(() => {
    const on = () => void load();
    window.addEventListener(IC_REPORT_CHANGED, on);
    return () => window.removeEventListener(IC_REPORT_CHANGED, on);
  }, [load]);

  const act = async (action: ReviewAction) => {
    if (!view) return;
    setBusy(true);
    setMsg(null);
    try {
      const body: Parameters<typeof WorkspaceService.act>[1] = { action, rationale: rationale.trim() || undefined };
      if (action === "decision_recorded") {
        body.decision = decision;
        body.conditions = conditions.split("\n").map((c) => c.trim()).filter(Boolean);
      }
      setView(await WorkspaceService.act(view.report_id, body));
      setRationale("");
    } catch (e) {
      setMsg(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  if (none) return <p className="text-sm text-muted-foreground">Generate an IC report to start the review.</p>;
  if (!view) return msg ? <p className="text-sm text-red-700">{msg}</p> : null;

  const next: [ReviewAction, string][] = {
    draft: [["submitted", "Submit for review"]],
    changes_requested: [["submitted", "Resubmit"]],
    submitted: [["approved", "Approve"], ["changes_requested", "Request changes"], ["rejected", "Reject"]],
    approved: [["decision_recorded", "Record decision"]],
    rejected: [],
    decided: [],
  }[view.state] as [ReviewAction, string][];
  const override = view.state === "approved" && view.recommendation && decision !== view.recommendation;

  return (
    <section aria-labelledby="icr" className="space-y-3">
      <h3 id="icr" className="text-base font-medium">Review and decision — report v{view.version}</h3>
      <p className="text-sm">
        State: <strong>{view.state.replace("_", " ")}</strong> · Rules-based recommendation:{" "}
        <strong>{view.recommendation ? LABEL[view.recommendation] ?? view.recommendation : "—"}</strong>
      </p>
      {view.decision && (
        <div className="border border-border rounded-md p-3 text-sm space-y-1">
          <div>Decision: <strong>{LABEL[view.decision.decision]}</strong> by {view.decision.role ?? "—"} ({new Date(view.decision.at).toLocaleString()})
            {view.decision.overrides_recommendation && <span className="ml-2 text-amber-700 font-medium">Overrides the recommendation</span>}</div>
          <div className="text-muted-foreground">{view.decision.rationale}</div>
          {view.decision.conditions && <ul className="list-disc pl-5">{view.decision.conditions.map((c) => <li key={c}>{c}</li>)}</ul>}
        </div>
      )}
      {next.length > 0 && (
        <div className="space-y-2 max-w-2xl">
          {view.state === "approved" && (
            <>
              <label className="text-sm block">Decision
                <select value={decision} onChange={(e) => setDecision(e.target.value)} className="ml-2 rounded-md border border-border bg-background px-2 py-1 text-sm">
                  {DECISIONS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}
                </select>
              </label>
              {decision === "invest_with_conditions" && (
                <label className="text-sm block">Conditions (one per line)
                  <textarea value={conditions} onChange={(e) => setConditions(e.target.value)} rows={3} className="mt-1 w-full rounded-md border border-border bg-background px-2 py-1 text-sm" />
                </label>
              )}
              {override && <p className="text-xs text-amber-700">This differs from the rules-based recommendation: explain the override (at least 50 characters).</p>}
            </>
          )}
          <label className="text-sm block">Rationale / comment
            <textarea value={rationale} onChange={(e) => setRationale(e.target.value)} rows={3} className="mt-1 w-full rounded-md border border-border bg-background px-2 py-1 text-sm" />
          </label>
          <div className="flex flex-wrap gap-2">
            {next.map(([a, l]) => <Button key={a} size="sm" disabled={busy} variant={a === "rejected" ? "destructive" : "default"} onClick={() => void act(a)}>{l}</Button>)}
            <Button size="sm" variant="outline" disabled={busy || !rationale.trim()} onClick={() => void act("comment")}>Comment</Button>
          </div>
        </div>
      )}
      {msg && <p role="status" className="text-sm text-red-700">{msg}</p>}
      <ol className="text-xs text-muted-foreground space-y-1 border-l border-border pl-3">
        {view.trail.map((t) => (
          <li key={t.id}>{new Date(t.at).toLocaleString()} · {t.actor_role ?? "?"} · {t.action.replace("_", " ")}{t.decision ? ` (${LABEL[t.decision]})` : ""}{t.rationale ? ` — ${t.rationale}` : ""}</li>
        ))}
      </ol>
    </section>
  );
}
