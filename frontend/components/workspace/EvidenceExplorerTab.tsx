"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { errorMessage } from "@/lib/apiClient";
import { formatDateTime } from "@/lib/format";
import { Button } from "@/components/ui/button";
import {
  CLASSIFICATIONS, DealWorkspaceService as S, VERIFICATION_ACTIONS, type StatementSummary, type StatementTrace,
} from "@/services/workspace";

const label = (s: string | null | undefined) => (s ? s.replaceAll("_", " ") : "—");
const CLASS_TONE: Record<string, string> = {
  verified_fact: "text-emerald-700", management_claim: "text-amber-700", third_party_claim: "text-sky-700",
  analyst_calculation: "text-foreground", analyst_interpretation: "text-foreground", hypothesis: "text-violet-700",
  unavailable: "text-muted-foreground", assumption: "text-orange-700",
};

/** Ways a number is commonly written (plain, grouped, Indian grouping, ratio as %). Mirrors the server's check
 * (backend/evidence/numbers.py) for the common forms, so the analyst sees the problem before saving. */
function numberForms(v: string): RegExp[] {
  const n = Number(v);
  if (v.trim() === "" || Number.isNaN(n)) return [];
  const forms = new Set<string>([v, String(n), n.toLocaleString("en-US", { maximumFractionDigits: 10 }),
    n.toLocaleString("en-IN", { maximumFractionDigits: 10 })]);
  const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const out = [...forms].map((f) => new RegExp(`(?<![\\d.,])${esc(f)}(?![\\d]|[.,]\\d)`));
  if (n !== 0 && Math.abs(n) <= 1) {
    const p = String(Number((n * 100).toFixed(10)));
    out.push(new RegExp(`(?<![\\d.,])${esc(p)}(\\s*(?:%|per\\s*cent|percent|pct))`, "i"));
  }
  return out;
}

function statesValue(text: string, v: string): RegExp | null {
  return numberForms(v).find((r) => r.test(text)) ?? null;
}

/** Replace the first statement of `from` in `text` with `to`, in the same form (percent stays percent). */
function replaceValue(text: string, from: string, to: string): string {
  const r = statesValue(text, from);
  if (!r) return text;
  const pct = r.source.includes("per");
  const toS = pct ? String(Number((Number(to) * 100).toFixed(10))) : to;
  return text.replace(r, (_m, suffix?: string) => (pct ? `${toS}${suffix ?? ""}` : toS));
}

/** Evidence explorer: every statement Apex holds for this deal, with its classification and verification,
 * the exact source quote and location behind each version, and the audit trail. Analysts verify, reclassify,
 * correct and comment; every change is a new version or event, and the original extraction stays visible. */
export function EvidenceExplorerTab({ dealId }: { dealId: string }) {
  const [items, setItems] = useState<StatementSummary[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [withdrawn, setWithdrawn] = useState(false);
  const [f, setF] = useState({ q: "", kind: "", module: "", classification: "", verification: "", flag: "" });
  const [selected, setSelected] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setItems((await S.statements(dealId, withdrawn)).items);
      setMsg(null);
    } catch (e) {
      setMsg(errorMessage(e, "Could not load evidence."));
    } finally {
      setLoading(false);
    }
  }, [dealId, withdrawn]);
  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  const distinct = (k: keyof StatementSummary) =>
    [...new Set(items.map((i) => i[k]).filter((v): v is string => typeof v === "string" && v !== ""))].sort();

  const shown = useMemo(() => {
    const q = f.q.trim().toLowerCase();
    return items.filter((i) =>
      (!f.kind || i.kind === f.kind) && (!f.module || i.module === f.module) &&
      (!f.classification || i.classification === f.classification) &&
      (!f.verification || i.verification === f.verification) &&
      (!f.flag || (f.flag === "review" && i.analyst_review_required) || (f.flag === "corrected" && i.analyst_corrected)) &&
      (!q || [i.text, i.metric, i.subject, i.key].some((x) => x?.toLowerCase().includes(q))));
  }, [items, f]);

  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const i of items) c[i.classification ?? "none"] = (c[i.classification ?? "none"] ?? 0) + 1;
    return c;
  }, [items]);
  const needReview = items.filter((i) => i.analyst_review_required).length;

  const select = (name: keyof typeof f, opts: string[], all: string) => (
    <select aria-label={all} value={f[name]} onChange={(e) => setF({ ...f, [name]: e.target.value })}
      className="rounded-md border border-border bg-background px-2 py-1.5 text-sm">
      <option value="">{all}</option>
      {opts.map((o) => <option key={o} value={o}>{label(o)}</option>)}
    </select>
  );

  if (loading) return <p role="status" className="text-sm text-muted-foreground">Loading evidence…</p>;

  return (
    <div className="space-y-4">
      <div>
        <h2 className="text-lg font-medium">Evidence register ({items.length})</h2>
        <p className="text-xs text-muted-foreground mt-1">
          {Object.entries(counts).map(([k, n]) => `${label(k)} ${n}`).join(" · ") || "No statements yet."}
          {needReview > 0 && <> · <strong className="text-amber-700">{needReview} need analyst review</strong></>}
        </p>
      </div>
      {items.length === 0 && (
        <p className="text-sm text-muted-foreground">
          Statements appear here once documents are processed and financial, market, consumer or diligence analysis has run.
        </p>
      )}
      <div className="flex flex-wrap gap-2 items-center">
        <input aria-label="Search statements" placeholder="Search text, metric, subject" value={f.q}
          onChange={(e) => setF({ ...f, q: e.target.value })}
          className="rounded-md border border-border bg-background px-3 py-1.5 text-sm w-56" />
        {select("kind", distinct("kind"), "All kinds")}
        {select("module", distinct("module"), "All modules")}
        {select("classification", [...CLASSIFICATIONS], "All classifications")}
        {select("verification", distinct("verification"), "All verification")}
        {select("flag", ["review", "corrected"], "Any flag")}
        <label className="text-xs text-muted-foreground flex items-center gap-1">
          <input type="checkbox" checked={withdrawn} onChange={(e) => setWithdrawn(e.target.checked)} /> Include withdrawn
        </label>
        <span className="text-xs text-muted-foreground">{shown.length} shown</span>
      </div>
      {msg && <p role="status" className="text-sm text-muted-foreground">{msg}</p>}

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
        <ul className="divide-y divide-border/50 border border-border/50 rounded-lg max-h-[70vh] overflow-auto" aria-label="Statements">
          {shown.map((i) => (
            <li key={i.id}>
              <button type="button" onClick={() => setSelected(i.id)} aria-current={selected === i.id}
                className={`w-full text-left p-3 text-sm hover:bg-secondary/40 ${selected === i.id ? "bg-secondary/60" : ""}`}>
                <div className="line-clamp-2">{i.text ?? i.key}</div>
                <div className="text-xs mt-1 flex flex-wrap gap-x-2">
                  <span className={CLASS_TONE[i.classification ?? ""] ?? ""}>{label(i.classification)}</span>
                  <span className="text-muted-foreground">{label(i.verification)}</span>
                  <span className="text-muted-foreground">{label(i.kind)}{i.module ? ` · ${label(i.module)}` : ""}</span>
                  {i.analyst_corrected && <span className="text-sky-700">corrected</span>}
                  {i.analyst_review_required && <span className="text-amber-700">needs review</span>}
                  {i.lifecycle && i.lifecycle !== "active" && <span className="text-muted-foreground">{i.lifecycle}</span>}
                </div>
              </button>
            </li>
          ))}
        </ul>
        <div>
          {selected ? <StatementDetail key={selected} id={selected} onChanged={load} />
            : <p className="text-sm text-muted-foreground p-3">Select a statement to see its sources, versions and audit trail.</p>}
        </div>
      </div>
    </div>
  );
}

function StatementDetail({ id, onChanged }: { id: string; onChanged: () => Promise<void> }) {
  const [tr, setTr] = useState<StatementTrace | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<"" | "verify" | "classify" | "correct" | "comment">("");
  const [form, setForm] = useState({ status: "analyst_verified", classification: "", text: "", value: "", unit: "", period: "", reason: "" });

  const load = useCallback(async () => {
    try {
      setTr(await S.statement(id));
    } catch (e) {
      setMsg(errorMessage(e, "Could not load the statement."));
    }
  }, [id]);
  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  if (!tr) return <p role="status" className="text-sm text-muted-foreground">{msg ?? "Loading…"}</p>;
  const st = tr.statement;
  const cur = tr.versions[tr.versions.length - 1];
  const active = (st.lifecycle ?? "active") === "active";

  const begin = (m: typeof mode) => {
    setMsg(null);
    setMode(m);
    setForm({ status: "analyst_verified", classification: st.classification ?? "", text: cur?.text ?? "",
      value: cur?.value ?? "", unit: cur?.unit ?? "", period: cur?.period ?? "", reason: "" });
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setMsg(null);
    try {
      if (mode === "verify") await S.verify(id, form.status, form.reason);
      else if (mode === "classify") await S.reclassify(id, form.classification, form.reason);
      else if (mode === "comment") await S.comment(id, form.reason);
      else if (mode === "correct") {
        const body: { text?: string; value?: string; unit?: string; period?: string; reason: string } = { reason: form.reason };
        if (form.text !== (cur?.text ?? "")) body.text = form.text;
        if (form.value !== (cur?.value ?? "")) body.value = form.value.trim();
        if (form.unit !== (cur?.unit ?? "")) body.unit = form.unit;
        if (form.period !== (cur?.period ?? "")) body.period = form.period;
        if (Object.keys(body).length === 1) {
          setMsg("Change at least one field.");
          setBusy(false);
          return;
        }
        await S.correct(id, body);
      }
      setMode("");
      await load();
      await onChanged();
      setMsg("Saved. The previous version is kept in the history below.");
    } catch (err) {
      setMsg(`Not saved: ${errorMessage(err)}`);
    } finally {
      setBusy(false);
    }
  };

  const field = "w-full rounded-md border border-border bg-background px-3 py-1.5 text-sm";
  const minReason = mode === "correct" ? 10 : mode === "comment" ? 1 : 3;

  return (
    <article aria-label="Statement detail" className="border border-border/50 rounded-lg p-4 space-y-4 text-sm">
      <header className="space-y-1">
        <p className="font-medium">{st.text}</p>
        <dl className="grid grid-cols-2 gap-x-4 gap-y-0.5 text-xs">
          <dt className="text-muted-foreground">Classification</dt><dd className={CLASS_TONE[st.classification ?? ""]}>{label(st.classification)}</dd>
          <dt className="text-muted-foreground">Verification</dt><dd>{label(st.verification)}</dd>
          <dt className="text-muted-foreground">Confidence</dt><dd>{label(st.confidence)}</dd>
          {st.value !== null && <><dt className="text-muted-foreground">Value</dt><dd>{st.value} {st.unit ?? ""}</dd></>}
          {(st.version_period || st.period) && <><dt className="text-muted-foreground">Period</dt><dd>{st.version_period ?? st.period}</dd></>}
          <dt className="text-muted-foreground">Kind / module</dt><dd>{label(st.kind)} / {label(st.module)}</dd>
          <dt className="text-muted-foreground">Current version</dt><dd>v{st.version} ({label(st.origin)})</dd>
          <dt className="text-muted-foreground">Key</dt><dd className="break-all">{st.key}</dd>
        </dl>
        {st.analyst_review_required && (
          <p className="text-xs text-amber-700">The source changed after an analyst reviewed this statement. Review it again.</p>
        )}
      </header>

      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" disabled={busy || !active} onClick={() => begin("verify")}>Verify / dispute</Button>
        <Button size="sm" variant="outline" disabled={busy || !active} onClick={() => begin("classify")}>Reclassify</Button>
        <Button size="sm" variant="outline" disabled={busy || !active} onClick={() => begin("correct")}>Correct</Button>
        <Button size="sm" variant="outline" disabled={busy} onClick={() => begin("comment")}>Comment</Button>
      </div>

      {mode && (
        <form onSubmit={submit} aria-label={`${mode} statement`} className="space-y-2 border-t border-border/50 pt-3">
          {mode === "verify" && (
            <div><label htmlFor="ev-status" className="text-xs text-muted-foreground">Verification</label>
              <select id="ev-status" value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value })} className={field}>
                {VERIFICATION_ACTIONS.map((v) => <option key={v} value={v}>{label(v)}</option>)}
              </select></div>
          )}
          {mode === "classify" && (
            <div><label htmlFor="ev-class" className="text-xs text-muted-foreground">Classification</label>
              <select id="ev-class" value={form.classification} onChange={(e) => setForm({ ...form, classification: e.target.value })} className={field}>
                {CLASSIFICATIONS.map((c) => <option key={c} value={c}>{label(c)}</option>)}
              </select></div>
          )}
          {mode === "correct" && (
            <>
              <div><label htmlFor="ev-text" className="text-xs text-muted-foreground">Text</label>
                <textarea id="ev-text" rows={3} value={form.text} onChange={(e) => setForm({ ...form, text: e.target.value })} className={field} /></div>
              <div className="grid grid-cols-3 gap-2">
                <div><label htmlFor="ev-value" className="text-xs text-muted-foreground">Value</label>
                  <input id="ev-value" inputMode="decimal" value={form.value} onChange={(e) => setForm({ ...form, value: e.target.value })} className={field} /></div>
                <div><label htmlFor="ev-unit" className="text-xs text-muted-foreground">Unit</label>
                  <input id="ev-unit" value={form.unit} onChange={(e) => setForm({ ...form, unit: e.target.value })} className={field} /></div>
                <div><label htmlFor="ev-period" className="text-xs text-muted-foreground">Period</label>
                  <input id="ev-period" value={form.period} onChange={(e) => setForm({ ...form, period: e.target.value })} className={field} /></div>
              </div>
              {cur?.value != null && form.value.trim() !== "" && form.value.trim() !== cur.value &&
                statesValue(form.text, cur.value) && !statesValue(form.text, form.value.trim()) && (
                <p role="alert" className="text-xs text-amber-800">
                  The text still states the old value ({cur.value}). Update it so text and value agree.{" "}
                  <button type="button" className="underline"
                    onClick={() => setForm({ ...form, text: replaceValue(form.text, cur.value!, form.value.trim()) })}>
                    Replace the number in the text
                  </button>
                </p>
              )}
              <p className="text-xs text-muted-foreground">A correction does not change the source evidence; it records the analyst&apos;s value alongside it.</p>
            </>
          )}
          <div><label htmlFor="ev-reason" className="text-xs text-muted-foreground">{mode === "comment" ? "Comment" : "Reason (recorded in the audit trail)"}</label>
            <textarea id="ev-reason" rows={2} required minLength={minReason} value={form.reason}
              onChange={(e) => setForm({ ...form, reason: e.target.value })} className={field} /></div>
          <div className="flex gap-2">
            <Button type="submit" size="sm" disabled={busy || form.reason.trim().length < minReason}>Save</Button>
            <Button type="button" size="sm" variant="outline" onClick={() => setMode("")}>Cancel</Button>
          </div>
        </form>
      )}
      {msg && <p role="status" className="text-xs text-muted-foreground">{msg}</p>}

      <section aria-label="Sources">
        <h3 className="font-medium mb-1">Sources (current version)</h3>
        {cur && cur.evidence.length ? (
          <ul className="space-y-2">
            {cur.evidence.map((e, n) => (
              <li key={n} className="border-l-2 border-border pl-3">
                <div className="text-xs text-muted-foreground">
                  {e.source?.title ?? e.source?.kind ?? "source"}{e.location ? ` · ${e.location}` : ""}
                  {e.source?.provenance ? ` · ${label(e.source.provenance)}` : ""}
                  {e.source?.reliability ? ` · reliability ${e.source.reliability}` : ""}
                  {e.role ? ` · ${e.role}` : ""}
                </div>
                {e.quote && <blockquote className="mt-0.5 italic">“{e.quote}”</blockquote>}
                <div className="text-xs">{e.quote ? (e.quote_verified ? "Quote found verbatim in the source" : "Quote NOT verified against the source") : "No quote recorded"}</div>
                {e.source?.url && <a href={e.source.url} target="_blank" rel="noreferrer" className="text-xs underline">Open source</a>}
              </li>
            ))}
          </ul>
        ) : <p className="text-xs text-muted-foreground">No source evidence attached to this version.</p>}
      </section>

      {tr.links.length > 0 && (
        <section aria-label="Related statements">
          <h3 className="font-medium mb-1">Related statements</h3>
          <ul className="space-y-1 text-xs">
            {tr.links.map((l) => (
              <li key={l.id} className={l.active ? "" : "line-through text-muted-foreground"}>
                {l.direction === "outgoing" ? label(l.relation) : `${label(l.relation)} (incoming)`}: {l.other.text}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section aria-label="Version history">
        <h3 className="font-medium mb-1">Version history ({tr.versions.length})</h3>
        <ol className="space-y-2 text-xs">
          {[...tr.versions].reverse().map((v) => (
            <li key={v.version} className="border border-border/50 rounded p-2">
              <div className="font-medium">v{v.version} · {label(v.origin)} · {label(v.classification)} · {label(v.verification)}
                {v.lifecycle !== "active" ? ` · ${v.lifecycle}` : ""}</div>
              <div>{v.text}{v.value !== null ? ` [${v.value}${v.unit ? ` ${v.unit}` : ""}${v.period ? `, ${v.period}` : ""}]` : ""}</div>
              <div className="text-muted-foreground">{v.change_reason ?? "original extraction"} · {v.recorded_at ? formatDateTime(v.recorded_at) : ""}</div>
            </li>
          ))}
        </ol>
      </section>

      <section aria-label="Audit trail">
        <h3 className="font-medium mb-1">Audit trail ({tr.events.length})</h3>
        <ul className="space-y-1 text-xs">
          {tr.events.map((e, n) => (
            <li key={n}>
              <span className="text-muted-foreground">{e.at ? formatDateTime(e.at) : ""}</span> {label(e.action)} by {e.actor}
              {e.comment ? `: ${e.comment}` : ""}
            </li>
          ))}
        </ul>
      </section>
    </article>
  );
}
