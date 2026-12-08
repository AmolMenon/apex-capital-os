"use client";

import { DiligenceWorkspace } from "@/components/diligence/DiligenceWorkspace";
import { DocumentsTab } from "@/components/workspace/DocumentsTab";
import { EvidenceExplorerTab } from "@/components/workspace/EvidenceExplorerTab";
import { FinancialsTab } from "@/components/workspace/FinancialsTab";
import { ICReviewPanel } from "@/components/workspace/ICReviewPanel";
import { MarketTab } from "@/components/workspace/MarketTab";
import { ModelInputsTab } from "@/components/workspace/ModelInputsTab";
import { ProfileTeamTab } from "@/components/workspace/ProfileTeamTab";
import { ResearchTab } from "@/components/workspace/ResearchTab";
import { RisksTab } from "@/components/workspace/RisksTab";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useCallback, useEffect, useRef, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { DealsService } from "@/services/deals";
import { DecisionsService, type HumanDecisionRecord } from "@/services/decisions";
import { ApiError, errorMessage } from "@/lib/apiClient";
import { formatDateTime } from "@/lib/format";
import { ErrorNotice } from "@/components/NotYetAvailable";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/context/AuthContext";
import type { Claim, Deal, EvidenceItem, WorkQueueItem } from "@/types";

/**
 * Deal workspace: one tab per module (overview, data room, financials, market, risks, diligence and IC report).
 * Every tab shows only what the API returns for this deal; empty states say what is missing.
 *
 * History (Phase 0):
 * Previously every deal id rendered the same hard-coded "Nova AI Investment
 * Case" with fixed market/financial text and permanent "autonomous agents are
 * compiling data" spinners. This page now shows only data the API returns for
 * this deal, plus clearly labelled placeholders for analysis that is not built.
 */
async function fetchDealData(dealId: string) {
  const [deal, evidence, claims, wq] = await Promise.all([
    DealsService.getDeal(dealId),
    DealsService.getEvidence(dealId),
    DealsService.getClaims(dealId),
    DealsService.getWorkQueue(dealId),
  ]);
  let icDecision: HumanDecisionRecord | null = null;
  try {
    icDecision = await DecisionsService.getHumanDecision(dealId);
  } catch (e) {
    if (!(e instanceof ApiError && e.status === 404)) throw e;
  }
  return { deal, evidence, claims, workQueue: wq.work_queue, icDecision };
}

export default function DealWorkspacePage() {
  const params = useParams<{ id: string }>();
  const dealId = params.id;

  const [deal, setDeal] = useState<Deal | null>(null);
  const [evidence, setEvidence] = useState<EvidenceItem[]>([]);
  const [claims, setClaims] = useState<Claim[]>([]);
  const [workQueue, setWorkQueue] = useState<WorkQueueItem[]>([]);
  const [icDecision, setIcDecision] = useState<HumanDecisionRecord | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const [version, setVersion] = useState(0);
  const reload = useCallback(async () => setVersion((v) => v + 1), []);

  useEffect(() => {
    let cancelled = false;
    fetchDealData(dealId)
      .then((data) => {
        if (cancelled) return;
        setDeal(data.deal);
        setEvidence(data.evidence);
        setClaims(data.claims);
        setWorkQueue(data.workQueue);
        setIcDecision(data.icDecision);
        setError(null);
      })
      .catch((e) => {
        if (!cancelled) setError(errorMessage(e, "Could not load this deal."));
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [dealId, version]);

  const documents = evidence.filter((e) => typeof e.id === "string" && e.id.startsWith("doc_"));

  const extract = async (documentId: number) => {
    setBusy(true);
    setNotice(null);
    try {
      const result = await DealsService.extractClaims(dealId, documentId);
      setNotice(`Extracted ${result.extracted_claims} claims from ${result.chunks_processed} of ${result.total_chunks} sections.`);
      await reload();
    } catch (e) {
      setNotice(`Claim extraction failed: ${errorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const upload = async (file: File) => {
    setBusy(true);
    setNotice(null);
    try {
      const res = await DealsService.uploadDeck(dealId, file);
      setNotice(`Uploaded ${res.filename}.`);
      await reload();
    } catch (e) {
      setNotice(`Upload failed: ${errorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };

  if (loading) return <div role="status" className="text-sm text-muted-foreground">Loading deal…</div>;
  if (error || !deal) return <ErrorNotice message={error ?? "Deal not found."} />;

  return (
    <div className="max-w-5xl space-y-8 pb-12">
      <header className="pb-6 border-b border-border/50">
        <Link href="/dashboard/deals" className="text-xs text-muted-foreground hover:underline">← Pipeline</Link>
        <h1 className="text-3xl font-semibold tracking-tight mt-2">{deal.title}</h1>
        <dl className="flex flex-wrap gap-x-6 gap-y-1 mt-3 text-sm text-muted-foreground">
          <div><dt className="inline">Company: </dt><dd className="inline text-foreground">{deal.subject?.name ?? "—"}</dd></div>
          <div><dt className="inline">Status: </dt><dd className="inline text-foreground">{deal.status ?? "—"}</dd></div>
          <div><dt className="inline">Created: </dt><dd className="inline">{formatDateTime(deal.created_at)}</dd></div>
          <div><dt className="inline">Updated: </dt><dd className="inline">{formatDateTime(deal.updated_at)}</dd></div>
        </dl>
        {deal.description && <p className="mt-3 text-sm">{deal.description}</p>}
      </header>

      {notice && <div role="status" className="rounded-md border border-border bg-secondary/40 p-3 text-sm">{notice}</div>}

      <Tabs defaultValue="overview" className="space-y-6">
        <TabsList className="flex-wrap h-auto">
          <TabsTrigger value="overview">Overview</TabsTrigger>
          <TabsTrigger value="profile">Profile &amp; team</TabsTrigger>
          <TabsTrigger value="dataroom">Data room</TabsTrigger>
          <TabsTrigger value="financials">Financials</TabsTrigger>
          <TabsTrigger value="models">Model inputs</TabsTrigger>
          <TabsTrigger value="market">Market</TabsTrigger>
          <TabsTrigger value="research">Research</TabsTrigger>
          <TabsTrigger value="risks">Risks</TabsTrigger>
          <TabsTrigger value="evidence">Evidence</TabsTrigger>
          <TabsTrigger value="diligence">Diligence &amp; IC report</TabsTrigger>
        </TabsList>
        <TabsContent value="profile"><ProfileTeamTab dealId={dealId} /></TabsContent>
        <TabsContent value="models"><ModelInputsTab dealId={dealId} /></TabsContent>
        <TabsContent value="evidence"><EvidenceExplorerTab dealId={dealId} /></TabsContent>
        <TabsContent value="dataroom"><DocumentsTab dealId={dealId} /></TabsContent>
        <TabsContent value="financials"><FinancialsTab dealId={dealId} /></TabsContent>
        <TabsContent value="market"><MarketTab dealId={dealId} /></TabsContent>
        <TabsContent value="research"><ResearchTab dealId={dealId} /></TabsContent>
        <TabsContent value="risks"><RisksTab dealId={dealId} /></TabsContent>
        <TabsContent value="diligence" className="space-y-8">
          <DiligenceWorkspace dealId={dealId} />
          <ICReviewPanel dealId={dealId} />
        </TabsContent>
        <TabsContent value="overview" className="space-y-8">
      <section aria-labelledby="docs" className="space-y-3">
        <div className="flex items-center justify-between">
          <h2 id="docs" className="text-lg font-medium">Pitch documents ({documents.length})</h2>
          <div>
            <input
              ref={fileInput}
              type="file"
              accept=".pdf,.txt,.md"
              className="hidden"
              aria-label="Upload document"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void upload(f);
                e.target.value = "";
              }}
            />
            <Button variant="outline" size="sm" disabled={busy} onClick={() => fileInput.current?.click()}>
              Upload document
            </Button>
          </div>
        </div>
        {documents.length === 0 ? (
          <p className="text-sm text-muted-foreground">No documents uploaded yet (PDF, TXT or MD).</p>
        ) : (
          <ul className="divide-y divide-border/50 border border-border/50 rounded-lg">
            {documents.map((d) => (
              <li key={d.id} className="p-3 flex items-center justify-between text-sm">
                <div>
                  <div className="font-medium">{d.title}</div>
                  <div className="text-xs text-muted-foreground">{d.content} · {formatDateTime(d.created_at)}</div>
                </div>
                <Button size="sm" disabled={busy} onClick={() => void extract(Number(String(d.id).slice(4)))}>
                  Extract claims
                </Button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="claims" className="space-y-3">
        <h2 id="claims" className="text-lg font-medium">Extracted claims ({claims.length})</h2>
        {claims.length === 0 ? (
          <p className="text-sm text-muted-foreground">No claims yet. Extract claims from an uploaded document.</p>
        ) : (
          <table className="w-full text-sm text-left border border-border/50 rounded-lg overflow-hidden">
            <thead className="bg-secondary/30">
              <tr>
                <th scope="col" className="px-3 py-2 font-medium text-muted-foreground">Claim</th>
                <th scope="col" className="px-3 py-2 font-medium text-muted-foreground">Provenance</th>
                <th scope="col" className="px-3 py-2 font-medium text-muted-foreground">Source span check</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/50">
              {claims.map((c) => (
                <tr key={c.id}>
                  <td className="px-3 py-2">{c.statement}</td>
                  <td className="px-3 py-2 text-muted-foreground">{c.provenance_type}</td>
                  <td className="px-3 py-2">{c.verification_status === "Verified" ? "Span found in source" : c.verification_status ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      {workQueue.length > 0 && (
        <section aria-labelledby="queue" className="space-y-3">
          <h2 id="queue" className="text-lg font-medium">Open work items ({workQueue.length})</h2>
          <ul className="list-disc pl-5 text-sm space-y-1">
            {workQueue.map((w) => (
              <li key={w.id}>{w.title}{w.priority ? ` (${w.priority})` : ""}</li>
            ))}
          </ul>
        </section>
      )}

      <IcDecisionPanel dealId={dealId} current={icDecision} onSaved={reload} />
        </TabsContent>
      </Tabs>
    </div>
  );
}

// Who may record the deal decision (the server enforces the same rule; M9).
const DECISION_ROLES = ["Partner", "Admin"];

function IcDecisionPanel({ dealId, current, onSaved }: { dealId: string; current: HumanDecisionRecord | null; onSaved: () => Promise<void> }) {
  const { user } = useAuth();
  const canRecord = !!user && DECISION_ROLES.includes(user.role);
  const [verdict, setVerdict] = useState("INVEST");
  const [rationale, setRationale] = useState("");
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rationale.trim()) {
      setMessage("A rationale is required.");
      return;
    }
    setSaving(true);
    setMessage(null);
    try {
      await DecisionsService.recordHumanDecision(dealId, { human_final_decision: verdict, human_rationale: rationale.trim() });
      setRationale("");
      setMessage("Decision recorded.");
      await onSaved();
    } catch (err) {
      setMessage(`Could not record decision: ${errorMessage(err)}`);
    } finally {
      setSaving(false);
    }
  };

  return (
    <section aria-labelledby="ic" className="space-y-3">
      <h2 id="ic" className="text-lg font-medium">Decision log</h2>
      <p className="text-xs text-muted-foreground">Quick record of the deal decision. The IC report review on the Diligence tab records the formal decision against a report version.</p>
      {current ? (
        <p className="text-sm">
          Current: <strong>{current.human_final_decision}</strong> — {current.human_rationale}{" "}
          <span className="text-muted-foreground">({formatDateTime(current.created_at)})</span>
        </p>
      ) : (
        <p className="text-sm text-muted-foreground">No decision recorded.</p>
      )}
      {!canRecord ? (
        <p className="text-sm text-muted-foreground" data-testid="decision-not-permitted">
          Only a partner or an administrator can record the deal decision.
        </p>
      ) : (
      <form onSubmit={save} className="flex flex-col gap-2 max-w-xl">
        <label htmlFor="ic-verdict" className="text-sm font-medium">Decision</label>
        <select id="ic-verdict" value={verdict} onChange={(e) => setVerdict(e.target.value)} className="rounded-md border border-border bg-background px-3 py-2 text-sm">
          <option value="INVEST">Invest</option>
          <option value="PASS">Pass</option>
          <option value="HOLD">Hold</option>
        </select>
        <label htmlFor="ic-rationale" className="text-sm font-medium">Rationale</label>
        <textarea id="ic-rationale" value={rationale} onChange={(e) => setRationale(e.target.value)} rows={3} className="rounded-md border border-border bg-background px-3 py-2 text-sm" />
        <div className="flex items-center gap-3">
          <Button type="submit" size="sm" disabled={saving}>{current ? "Revise decision" : "Record decision"}</Button>
          {message && <span role="status" className="text-sm text-muted-foreground">{message}</span>}
        </div>
      </form>
      )}
    </section>
  );
}
