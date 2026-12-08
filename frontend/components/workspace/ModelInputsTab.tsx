"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { errorMessage } from "@/lib/apiClient";
import { formatDateTime } from "@/lib/format";
import { Button } from "@/components/ui/button";
import { DealWorkspaceService as S, type Calculation, type FinModel } from "@/services/workspace";

type Json = Record<string, unknown>;

/** Example STRUCTURES for each model kind. Every value is a placeholder to be replaced with the deal's own numbers;
 * saving requires the analyst to state where the assumptions came from. */
export const TEMPLATES: Record<string, { help: string; inputs: Json }> = {
  scenarios: {
    help: "Monthly projection per scenario: revenue growth, margins, fixed costs and cash. Rates are decimals (0.05 = 5%). Base is required.",
    inputs: {
      currency: "INR", buffer_months: 6,
      scenarios: {
        base: { start_monthly_revenue: 1000000, monthly_growth: "0.04", gross_margin: "0.6", variable_cost_pct: "0.15",
          marketing_pct: "0.25", fixed_costs_monthly: 400000, opening_cash: 20000000, months: 36 },
        bear: { start_monthly_revenue: 1000000, monthly_growth: "0.01", gross_margin: "0.55", variable_cost_pct: "0.17",
          marketing_pct: "0.3", fixed_costs_monthly: 400000, opening_cash: 20000000, months: 36 },
      },
    },
  },
  cap_table_round: {
    help: "Current holdings, the option pool and the proposed round. Optional waterfall_exit_values gives liquidation-preference payouts.",
    inputs: {
      cap_table: { classes: [{ name: "Common", is_common: true }],
        holdings: [{ holder: "Founders", share_class: "Common", shares: 8000000 }], pool_unallocated: 1000000 },
      round: { pre_money: 90000000, investments: { Fund: 30000000 },
        new_class: { name: "Series A", seniority: 1, liq_pref_multiple: 1 } },
      waterfall_exit_values: [400000000],
    },
  },
  exit_returns: {
    help: "Investment cash flows and exit scenarios. Either name a saved cap table model (cap_table_model, fund_holder) or give entry_ownership and future_rounds.",
    inputs: {
      currency: "INR", investments: [{ date: "2026-01-01", amount: 30000000 }],
      cap_table_model: "default", fund_holder: "Fund",
      exit_scenarios: [{ name: "base", exit_value: 1500000000, exit_date: "2031-01-01" }],
    },
  },
  cohorts: {
    help: "Customers acquired per cohort with revenue (and optionally active customers) by month since acquisition. Projected LTV needs a stated retention decay.",
    inputs: {
      currency: "INR", cac: 300, contribution_margin_pct: "0.35", horizon_months: 24,
      cohorts: [{ label: "2025-01", customers: 1000, revenue_by_month: [600000, 250000, 180000, 150000],
        active_by_month: [1000, 380, 290, 240] }],
    },
  },
  inventory_ageing: {
    help: "Inventory at cost by age bucket.",
    inputs: { buckets: { "0-30": 0, "31-90": 0, "91-180": 0, "181-365": 0, "365+": 0 } },
  },
  fx: {
    help: "Currency conversions at a stated rate, date and source.",
    inputs: { conversions: [{ amount: 1000000, rate: "0.012", from: "INR", to: "USD", rate_date: "2026-01-01", rate_source: "state the source" }] },
  },
  analysis_config: {
    help: "Overrides the contribution-margin definition used by the financial analysis.",
    inputs: { cm_definition: "d2c_standard" },
  },
};

type Leaf = { path: (string | number)[]; value: string | number | boolean | null };

function leaves(o: unknown, path: (string | number)[] = []): Leaf[] {
  if (Array.isArray(o)) return o.flatMap((v, i) => leaves(v, [...path, i]));
  if (o && typeof o === "object") return Object.entries(o).flatMap(([k, v]) => leaves(v, [...path, k]));
  return [{ path, value: o as Leaf["value"] }];
}

function setAt(o: unknown, path: (string | number)[], value: unknown): unknown {
  if (!path.length) return value;
  const [h, ...rest] = path;
  if (Array.isArray(o)) return o.map((v, i) => (i === h ? setAt(v, rest, value) : v));
  const obj = (o ?? {}) as Json;
  return { ...obj, [h]: setAt(obj[h as string], rest, value) };
}

function show(v: unknown): string {
  if (v === null || v === undefined) return "—";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

/** Model inputs: the analyst-entered assumptions behind cap table, returns, scenarios, cohorts, FX and inventory
 * models. Every assumption is shown and editable; Preview computes without storing; Save stores a new version
 * and its calculation run (formula, inputs and assumptions for every output). */
export function ModelInputsTab({ dealId }: { dealId: string }) {
  const [models, setModels] = useState<FinModel[]>([]);
  const [kinds, setKinds] = useState<string[]>([]);
  const [engine, setEngine] = useState<string>("");
  const [kind, setKind] = useState("scenarios");
  const [name, setName] = useState("default");
  const [inputs, setInputs] = useState<Json>(TEMPLATES.scenarios.inputs);
  const [raw, setRaw] = useState(JSON.stringify(TEMPLATES.scenarios.inputs, null, 2));
  const [rawError, setRawError] = useState<string | null>(null);
  const [basis, setBasis] = useState("");
  const [fromTemplate, setFromTemplate] = useState(true);
  const [loadedFrom, setLoadedFrom] = useState<string | null>(null);
  const [result, setResult] = useState<{ stored: boolean; sections: Record<string, Calculation[]>; label: string } | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [ms, eng] = await Promise.all([S.models(dealId), S.engine()]);
      setModels(ms.items);
      setKinds(eng.model_kinds);
      setEngine(eng.engine_version);
    } catch (e) {
      setMsg(errorMessage(e, "Could not load models."));
    }
  }, [dealId]);
  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  const replace = (next: Json) => {
    setInputs(next);
    setRaw(JSON.stringify(next, null, 2));
    setRawError(null);
    setResult(null);
  };

  const startNew = (k: string) => {
    setKind(k);
    setName("default");
    setLoadedFrom(null);
    setFromTemplate(true);
    setBasis("");
    setMsg(null);
    replace(TEMPLATES[k]?.inputs ?? {});
  };

  const open = async (mm: FinModel) => {
    setBusy(true);
    setMsg(null);
    try {
      const r = await S.model(mm.id);
      setKind(r.model.kind);
      setName(r.model.name);
      setLoadedFrom(`${r.model.kind} / ${r.model.name} v${r.model.version_no}`);
      setFromTemplate(false);
      setBasis(r.model.notes ?? "");
      replace(r.model.inputs);
      if (r.run) setResult({ stored: true, sections: r.run.sections, label: `Stored run for v${r.model.version_no} (${formatDateTime(r.run.created_at)})` });
    } catch (e) {
      setMsg(errorMessage(e, "Could not open the model."));
    } finally {
      setBusy(false);
    }
  };

  const onRaw = (text: string) => {
    setRaw(text);
    try {
      const v = JSON.parse(text);
      if (!v || typeof v !== "object" || Array.isArray(v)) throw new Error("inputs must be a JSON object");
      setInputs(v);
      setRawError(null);
      setResult(null);
    } catch (e) {
      setRawError(e instanceof Error ? e.message : "invalid JSON");
    }
  };

  const editLeaf = (l: Leaf, text: string) => {
    let v: unknown = text;
    if (typeof l.value === "number") v = text.trim() === "" ? null : Number.isNaN(Number(text)) ? text : Number(text);
    else if (typeof l.value === "boolean") v = text === "true";
    replace(setAt(inputs, l.path, v) as Json);
  };

  const preview = async () => {
    setBusy(true);
    setMsg(null);
    try {
      const r = await S.preview(dealId, kind, inputs);
      setResult({ stored: false, sections: r.sections, label: `Preview, not stored (engine ${r.engine_version})` });
    } catch (e) {
      setResult(null);
      setMsg(`The engine could not compute these inputs: ${errorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (basis.trim().length < 10) {
      setMsg("State where these assumptions come from (at least 10 characters) before saving.");
      return;
    }
    setBusy(true);
    setMsg(null);
    try {
      const r = await S.saveModel(dealId, { kind, name: name.trim() || "default", inputs, notes: basis.trim() });
      setLoadedFrom(`${r.model.kind} / ${r.model.name} v${r.model.version_no}`);
      setFromTemplate(false);
      setResult({ stored: true, sections: r.run.sections, label: `Saved as v${r.model.version_no}; run ${r.run.id}` });
      await load();
    } catch (e) {
      setMsg(`Not saved: ${errorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const ls = useMemo(() => leaves(inputs), [inputs]);
  const field = "rounded-md border border-border bg-background px-2 py-1 text-sm";

  return (
    <div className="space-y-8">
      <section aria-labelledby="models-h" className="space-y-2">
        <h2 id="models-h" className="text-lg font-medium">Saved models ({models.length})</h2>
        <p className="text-xs text-muted-foreground">Latest version of each model. Saving again creates a new version; earlier versions and their runs are kept.</p>
        {models.length === 0 ? <p className="text-sm text-muted-foreground">No models saved for this deal.</p> : (
          <table className="w-full text-sm border border-border/50">
            <thead className="bg-secondary/30 text-left text-muted-foreground">
              <tr><th className="px-3 py-2 font-medium">Kind</th><th className="px-3 py-2 font-medium">Name</th><th className="px-3 py-2 font-medium">Version</th><th className="px-3 py-2 font-medium">Basis</th><th /></tr>
            </thead>
            <tbody className="divide-y divide-border/50">
              {models.map((mm) => (
                <tr key={mm.id}>
                  <td className="px-3 py-2">{mm.kind.replaceAll("_", " ")}</td>
                  <td className="px-3 py-2">{mm.name}</td>
                  <td className="px-3 py-2">v{mm.version_no}</td>
                  <td className="px-3 py-2 text-muted-foreground">{mm.notes ?? "—"}</td>
                  <td className="px-3 py-2 text-right"><Button size="sm" variant="outline" disabled={busy} onClick={() => void open(mm)}>Open</Button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section aria-labelledby="edit-h" className="space-y-3">
        <h2 id="edit-h" className="text-lg font-medium">{loadedFrom ? `Editing ${loadedFrom}` : "New model"}</h2>
        <div className="flex flex-wrap items-end gap-2">
          <div>
            <label htmlFor="mi-kind" className="block text-xs text-muted-foreground">Model kind</label>
            <select id="mi-kind" value={kind} onChange={(e) => startNew(e.target.value)} className={field}>
              {(kinds.length ? kinds : Object.keys(TEMPLATES)).map((k) => <option key={k} value={k}>{k.replaceAll("_", " ")}</option>)}
            </select>
          </div>
          <div>
            <label htmlFor="mi-name" className="block text-xs text-muted-foreground">Name</label>
            <input id="mi-name" value={name} onChange={(e) => setName(e.target.value)} className={field} />
          </div>
          {engine && <span className="text-xs text-muted-foreground">Engine {engine}</span>}
        </div>
        <p className="text-xs text-muted-foreground">{TEMPLATES[kind]?.help ?? (kind === "market_sizing" ? "Market sizing is edited on the Market tab." : "")}</p>
        {fromTemplate && (
          <p role="note" className="text-xs rounded border border-amber-300 bg-amber-50 text-amber-900 p-2">
            These are example values that show the structure only. Replace every value with the deal&apos;s own numbers before saving.
          </p>
        )}

        <div className="grid gap-4 lg:grid-cols-2">
          <div>
            <h3 className="text-sm font-medium mb-1">Assumptions ({ls.length})</h3>
            <table className="w-full text-sm border border-border/50" aria-label="Assumptions">
              <tbody className="divide-y divide-border/50">
                {ls.map((l) => {
                  const key = l.path.join(".");
                  return (
                    <tr key={key}>
                      <th scope="row" className="px-2 py-1 text-left font-normal text-xs text-muted-foreground break-all">{key}</th>
                      <td className="px-2 py-1">
                        <input aria-label={key} value={l.value === null ? "" : String(l.value)} onChange={(e) => editLeaf(l, e.target.value)}
                          className={`${field} w-full`} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <div>
            <label htmlFor="mi-raw" className="text-sm font-medium">Inputs (JSON): add or remove rows, scenarios or holdings here</label>
            <textarea id="mi-raw" rows={18} value={raw} onChange={(e) => onRaw(e.target.value)} spellCheck={false}
              className="w-full font-mono text-xs rounded-md border border-border bg-background p-2" />
            {rawError && <p role="alert" className="text-xs text-red-700">{rawError}</p>}
          </div>
        </div>

        <div>
          <label htmlFor="mi-basis" className="block text-xs text-muted-foreground">Source of these assumptions (required to save; e.g. &quot;Term sheet draft 2, 2026-11-30; IC base case&quot;)</label>
          <input id="mi-basis" value={basis} onChange={(e) => setBasis(e.target.value)} className={`${field} w-full`} />
        </div>
        <div className="flex items-center gap-2">
          <Button size="sm" variant="outline" disabled={busy || !!rawError} onClick={() => void preview()}>Preview (not stored)</Button>
          <Button size="sm" disabled={busy || !!rawError} onClick={() => void save()}>Save new version</Button>
          {msg && <span role="status" className="text-sm text-muted-foreground">{msg}</span>}
        </div>
      </section>

      {result && <Outputs result={result} />}
    </div>
  );
}

function Outputs({ result }: { result: { stored: boolean; sections: Record<string, Calculation[]>; label: string } }) {
  const sections = Object.entries(result.sections);
  return (
    <section aria-labelledby="out-h" className="space-y-3">
      <h2 id="out-h" className="text-lg font-medium">Calculation outputs</h2>
      <p className="text-xs text-muted-foreground">{result.label}</p>
      {sections.length === 0 && <p className="text-sm text-muted-foreground">The engine returned no calculations for these inputs.</p>}
      {sections.map(([sec, calcs]) => (
        <div key={sec} className="space-y-2">
          <h3 className="text-sm font-medium">{sec.replaceAll("_", " ")}</h3>
          {calcs.map((c, n) => (
            <details key={c.id ?? `${sec}-${n}`} className="border border-border/50 rounded p-2 text-sm">
              <summary className="cursor-pointer">
                <span className="font-medium">{c.metric}</span>{c.period ? ` (${c.period})` : ""}{" "}
                <span className={c.validation?.status === "valid" ? "text-muted-foreground" : "text-amber-700"}>· {c.validation?.status}</span>
                {typeof c.value !== "object" || c.value === null ? <> = <strong>{show(c.value)}</strong> {c.unit === "currency" ? (c.currency ?? "") : (c.unit ?? "")}</> : null}
              </summary>
              <dl className="mt-2 grid grid-cols-[8rem_1fr] gap-x-3 gap-y-1 text-xs">
                <dt className="text-muted-foreground">Formula</dt><dd>{c.formula} <span className="text-muted-foreground">({c.formula_version})</span></dd>
                {c.validation?.issues?.length ? <><dt className="text-muted-foreground">Issues</dt><dd className="text-amber-700">{c.validation.issues.join("; ")}</dd></> : null}
                {c.inputs?.length ? <><dt className="text-muted-foreground">Inputs</dt><dd>{c.inputs.map((i) => `${i.name} = ${show(i.value)}`).join("; ")}</dd></> : null}
                {c.assumptions?.length ? <><dt className="text-muted-foreground">Assumptions</dt><dd>{c.assumptions.map(show).join("; ")}</dd></> : null}
                {typeof c.value === "object" && c.value !== null && (
                  <><dt className="text-muted-foreground">Value</dt><dd><pre className="whitespace-pre-wrap break-all max-h-64 overflow-auto">{JSON.stringify(c.value, null, 1)}</pre></dd></>
                )}
              </dl>
            </details>
          ))}
        </div>
      ))}
    </section>
  );
}
