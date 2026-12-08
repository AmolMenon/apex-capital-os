"use client";

import { useCallback, useEffect, useState } from "react";
import { errorMessage } from "@/lib/apiClient";
import { formatDateTime } from "@/lib/format";
import { Button } from "@/components/ui/button";
import {
  DealWorkspaceService as S, WorkspaceService, type DealOptions, type DealProfile, type Person, type PersonInput,
  type TeamMember, type WorkspaceMember,
} from "@/services/workspace";

type FieldDef = { key: string; label: string; type?: "text" | "number" | "textarea" | "stage" | "model"; hint?: string };

const COMPANY: FieldDef[] = [
  { key: "company_name", label: "Company name" },
  { key: "legal_name", label: "Legal name" },
  { key: "website", label: "Website" },
  { key: "country", label: "Country" },
  { key: "city", label: "City" },
  { key: "founded_year", label: "Founded (year)", type: "number" },
  { key: "sector", label: "Sector" },
  { key: "sub_sector", label: "Sub-sector" },
  { key: "business_model", label: "Business model", type: "model", hint: "Selects the contribution-margin definition and sector pack" },
  { key: "description", label: "Description", type: "textarea" },
];
const ROUND: FieldDef[] = [
  { key: "stage", label: "Pipeline stage", type: "stage" },
  { key: "round_name", label: "Round" },
  { key: "instrument", label: "Instrument" },
  { key: "currency", label: "Currency (ISO code)" },
  { key: "round_size", label: "Round size", type: "number" },
  { key: "proposed_cheque", label: "Proposed cheque", type: "number" },
  { key: "pre_money_valuation", label: "Pre-money valuation", type: "number" },
  { key: "target_ownership_pct", label: "Target ownership (%)", type: "number", hint: "0 to 100" },
  { key: "lead_investor", label: "Lead investor" },
  { key: "deal_source", label: "Deal source" },
];
const ALL = [...COMPANY, ...ROUND];

const str = (v: unknown) => (v === null || v === undefined ? "" : String(v));

/** Deal profile (company and round terms), deal team and the company's people. Every save is versioned on the
 * server: a profile edit carries the version it was based on, so a concurrent edit is refused rather than lost. */
export function ProfileTeamTab({ dealId }: { dealId: string }) {
  const [profile, setProfile] = useState<DealProfile | null>(null);
  const [options, setOptions] = useState<DealOptions | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [p, o] = await Promise.all([WorkspaceService.profile(dealId), S.options()]);
      setProfile(p);
      setOptions(o);
      setDraft(Object.fromEntries(ALL.map((f) => [f.key, str(p[f.key])])));
    } catch (e) {
      setMsg(errorMessage(e, "Could not load the deal profile."));
    }
  }, [dealId]);
  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  const changed = profile ? ALL.filter((f) => draft[f.key] !== str(profile[f.key])) : [];

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!profile || changed.length === 0) return;
    const body: Record<string, unknown> = { expected_version: profile.version_no };
    for (const f of changed) {
      const v = draft[f.key].trim();
      body[f.key] = v === "" ? null : f.key === "founded_year" ? Number(v) : v;
    }
    setBusy(true);
    setMsg(null);
    try {
      const p = await S.saveProfile(dealId, body);
      setProfile(p);
      setDraft(Object.fromEntries(ALL.map((f) => [f.key, str(p[f.key])])));
      setMsg(`Saved ${changed.length} field(s). Profile version ${p.version_no}.`);
    } catch (err) {
      setMsg(`Save failed: ${errorMessage(err)}`);
    } finally {
      setBusy(false);
    }
  };

  const input = (f: FieldDef) => {
    const id = `pf-${f.key}`;
    const common = { id, value: draft[f.key] ?? "", className: "w-full rounded-md border border-border bg-background px-3 py-1.5 text-sm",
      onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) =>
        setDraft((d) => ({ ...d, [f.key]: e.target.value })) };
    let control;
    if (f.type === "textarea") control = <textarea rows={3} {...common} />;
    else if (f.type === "stage")
      control = <select {...common}>{(options?.stages ?? []).map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}</select>;
    else if (f.type === "model")
      control = (
        <select {...common}>
          <option value="">Not set</option>
          {(options?.business_models ?? []).map((b) => <option key={b} value={b}>{b.replaceAll("_", " ")}</option>)}
        </select>
      );
    else control = <input type="text" inputMode={f.type === "number" ? "decimal" : undefined} {...common} />;
    return (
      <div key={f.key} className={f.type === "textarea" ? "sm:col-span-2" : ""}>
        <label htmlFor={id} className="text-xs font-medium text-muted-foreground">{f.label}</label>
        {control}
        {f.hint && <p className="text-xs text-muted-foreground mt-0.5">{f.hint}</p>}
      </div>
    );
  };

  if (!profile) return <p role="status" className="text-sm text-muted-foreground">{msg ?? "Loading profile…"}</p>;

  return (
    <div className="space-y-10">
      <form onSubmit={save} aria-labelledby="profile-h" className="space-y-4">
        <div className="flex items-baseline justify-between">
          <h2 id="profile-h" className="text-lg font-medium">Deal profile</h2>
          <span className="text-xs text-muted-foreground">
            {profile.profile_exists ? `Version ${profile.version_no}${profile.updated_at ? ` · updated ${formatDateTime(String(profile.updated_at))}` : ""}` : "Not saved yet: values shown are defaults"}
            {profile.archived ? " · archived" : ""}
          </span>
        </div>
        <fieldset className="grid gap-3 sm:grid-cols-2">
          <legend className="text-sm font-medium mb-2">Company</legend>
          {COMPANY.map(input)}
        </fieldset>
        <fieldset className="grid gap-3 sm:grid-cols-2">
          <legend className="text-sm font-medium mb-2">Round terms</legend>
          {ROUND.map(input)}
        </fieldset>
        <p className="text-xs text-muted-foreground">
          Round terms entered here appear in the IC report as recorded by the deal team, not as verified facts.
        </p>
        <div className="flex items-center gap-3">
          <Button type="submit" size="sm" disabled={busy || changed.length === 0}>
            {changed.length ? `Save ${changed.length} change(s)` : "No changes"}
          </Button>
          {changed.length > 0 && (
            <Button type="button" variant="outline" size="sm" disabled={busy}
              onClick={() => setDraft(Object.fromEntries(ALL.map((f) => [f.key, str(profile[f.key])])))}>Discard</Button>
          )}
          {msg && <span role="status" className="text-sm text-muted-foreground">{msg}</span>}
        </div>
      </form>

      <TeamSection dealId={dealId} roles={options?.team_roles ?? []} />
      <PeopleSection dealId={dealId} basisOptions={options?.person_basis ?? []} />
    </div>
  );
}

function TeamSection({ dealId, roles }: { dealId: string; roles: string[] }) {
  const [team, setTeam] = useState<TeamMember[]>([]);
  const [assignable, setAssignable] = useState<WorkspaceMember[]>([]);
  const [userId, setUserId] = useState("");
  const [role, setRole] = useState("analyst");
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await S.team(dealId);
      setTeam(r.items);
      setAssignable(r.assignable);
    } catch (e) {
      setMsg(errorMessage(e, "Could not load the deal team."));
    }
  }, [dealId]);
  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  const run = async (label: string, fn: () => Promise<{ items: TeamMember[] }>) => {
    setBusy(true);
    setMsg(null);
    try {
      setTeam((await fn()).items);
    } catch (e) {
      setMsg(`${label} failed: ${errorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const onTeam = new Set(team.map((t) => t.user_id));
  const candidates = assignable.filter((a) => !onTeam.has(a.id));

  return (
    <section aria-labelledby="team-h" className="space-y-3">
      <h2 id="team-h" className="text-lg font-medium">Deal team ({team.length})</h2>
      {team.length === 0 ? (
        <p className="text-sm text-muted-foreground">No one is assigned to this deal yet.</p>
      ) : (
        <table className="w-full text-sm border border-border/50">
          <thead className="bg-secondary/30 text-left text-muted-foreground">
            <tr><th className="px-3 py-2 font-medium">Name</th><th className="px-3 py-2 font-medium">Role on deal</th><th className="px-3 py-2 font-medium">Added</th><th /></tr>
          </thead>
          <tbody className="divide-y divide-border/50">
            {team.map((t) => (
              <tr key={t.id}>
                <td className="px-3 py-2">{t.name} <span className="text-xs text-muted-foreground">{t.email}</span></td>
                <td className="px-3 py-2">{t.role}</td>
                <td className="px-3 py-2 text-muted-foreground">{formatDateTime(t.added_at)}</td>
                <td className="px-3 py-2 text-right">
                  <Button size="sm" variant="outline" disabled={busy}
                    onClick={() => void run("Remove", () => S.removeTeam(dealId, t.id))}>Remove</Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="flex flex-wrap items-end gap-2">
        <div>
          <label htmlFor="team-user" className="block text-xs text-muted-foreground">Workspace member</label>
          <select id="team-user" value={userId} onChange={(e) => setUserId(e.target.value)}
            className="rounded-md border border-border bg-background px-3 py-1.5 text-sm">
            <option value="">Choose…</option>
            {candidates.map((c) => <option key={c.id} value={c.id}>{c.name} ({c.role})</option>)}
          </select>
        </div>
        <div>
          <label htmlFor="team-role" className="block text-xs text-muted-foreground">Role</label>
          <select id="team-role" value={role} onChange={(e) => setRole(e.target.value)}
            className="rounded-md border border-border bg-background px-3 py-1.5 text-sm">
            {roles.map((r) => <option key={r} value={r}>{r}</option>)}
          </select>
        </div>
        <Button size="sm" disabled={busy || !userId}
          onClick={() => void run("Add", () => S.addTeam(dealId, Number(userId), role)).then(() => setUserId(""))}>
          Add to team
        </Button>
        {candidates.length === 0 && <span className="text-xs text-muted-foreground">Every workspace member is already on the team.</span>}
      </div>
      {msg && <p role="status" className="text-sm text-muted-foreground">{msg}</p>}
    </section>
  );
}

type PersonForm = { name: string; title: string; background: string; profile_url: string; notes: string;
  is_founder: boolean; equity_pct: string; basis: string };
const EMPTY_PERSON: PersonForm = {
  name: "", title: "", background: "", profile_url: "", notes: "", is_founder: true, equity_pct: "", basis: "management_claim" };

function PeopleSection({ dealId, basisOptions }: { dealId: string; basisOptions: string[] }) {
  const [people, setPeople] = useState<Person[]>([]);
  const [showInactive, setShowInactive] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);   // person id, "new" or null
  const [form, setForm] = useState<PersonForm>(EMPTY_PERSON);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setPeople((await S.people(dealId, showInactive)).items);
    } catch (e) {
      setMsg(errorMessage(e, "Could not load people."));
    }
  }, [dealId, showInactive]);
  useEffect(() => { void Promise.resolve().then(load); }, [load]);

  const open = (p: Person | null) => {
    setMsg(null);
    setEditing(p ? p.id : "new");
    setForm(p ? { name: p.name, title: p.title ?? "", background: p.background ?? "", profile_url: p.profile_url ?? "",
      notes: p.notes ?? "", is_founder: p.is_founder, equity_pct: p.equity_pct ?? "", basis: p.basis } : EMPTY_PERSON);
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const body: PersonInput = { name: form.name, title: form.title || null, background: form.background || null,
      profile_url: form.profile_url || null, notes: form.notes || null, is_founder: form.is_founder,
      equity_pct: form.equity_pct.trim() === "" ? null : form.equity_pct.trim(), basis: form.basis };
    setBusy(true);
    setMsg(null);
    try {
      if (editing === "new") await S.addPerson(dealId, body);
      else if (editing) await S.updatePerson(editing, body);
      setEditing(null);
      await load();
    } catch (err) {
      setMsg(`Save failed: ${errorMessage(err)}`);
    } finally {
      setBusy(false);
    }
  };

  const deactivate = async (p: Person) => {
    if (!window.confirm(`Mark ${p.name} as no longer with the company? The record is kept.`)) return;
    setBusy(true);
    try {
      await S.deactivatePerson(p.id);
      await load();
    } catch (e) {
      setMsg(`Update failed: ${errorMessage(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const field = "w-full rounded-md border border-border bg-background px-3 py-1.5 text-sm";

  return (
    <section aria-labelledby="people-h" className="space-y-3">
      <div className="flex items-center justify-between">
        <h2 id="people-h" className="text-lg font-medium">Founders and management ({people.length})</h2>
        <div className="flex items-center gap-3">
          <label className="text-xs text-muted-foreground flex items-center gap-1">
            <input type="checkbox" checked={showInactive} onChange={(e) => setShowInactive(e.target.checked)} /> Show former
          </label>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => open(null)}>Add person</Button>
        </div>
      </div>
      <p className="text-xs text-muted-foreground">
        The basis says where the information came from. Equity from the company is a management claim until checked against the cap table.
      </p>
      {people.length === 0 && editing === null && <p className="text-sm text-muted-foreground">No founders or managers recorded.</p>}
      <ul className="divide-y divide-border/50 border border-border/50 rounded-lg">
        {people.map((p) => (
          <li key={p.id} className="p-3 text-sm flex items-start justify-between gap-4">
            <div className={p.active ? "" : "opacity-60"}>
              <div className="font-medium">
                {p.name}{p.title ? `, ${p.title}` : ""}{p.is_founder ? " · founder" : ""}{!p.active ? " · former" : ""}
              </div>
              <div className="text-xs text-muted-foreground">
                {p.equity_pct ? `Equity ${p.equity_pct}% · ` : ""}basis: {p.basis.replaceAll("_", " ")}
              </div>
              {p.background && <p className="mt-1">{p.background}</p>}
              {p.notes && <p className="mt-1 text-muted-foreground">{p.notes}</p>}
            </div>
            {p.active && (
              <div className="flex gap-2 shrink-0">
                <Button size="sm" variant="outline" disabled={busy} onClick={() => open(p)}>Edit</Button>
                <Button size="sm" variant="outline" disabled={busy} onClick={() => void deactivate(p)}>Mark former</Button>
              </div>
            )}
          </li>
        ))}
      </ul>
      {editing !== null && (
        <form onSubmit={submit} aria-label={editing === "new" ? "Add person" : "Edit person"}
          className="grid gap-3 sm:grid-cols-2 border border-border/50 rounded-lg p-4">
          <div><label htmlFor="ps-name" className="text-xs text-muted-foreground">Name</label>
            <input id="ps-name" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} className={field} /></div>
          <div><label htmlFor="ps-title" className="text-xs text-muted-foreground">Title</label>
            <input id="ps-title" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} className={field} /></div>
          <div><label htmlFor="ps-equity" className="text-xs text-muted-foreground">Equity (%)</label>
            <input id="ps-equity" inputMode="decimal" value={form.equity_pct} onChange={(e) => setForm({ ...form, equity_pct: e.target.value })} className={field} /></div>
          <div><label htmlFor="ps-basis" className="text-xs text-muted-foreground">Basis</label>
            <select id="ps-basis" value={form.basis} onChange={(e) => setForm({ ...form, basis: e.target.value })} className={field}>
              {basisOptions.map((b) => <option key={b} value={b}>{b.replaceAll("_", " ")}</option>)}
            </select></div>
          <div className="sm:col-span-2"><label htmlFor="ps-bg" className="text-xs text-muted-foreground">Background</label>
            <textarea id="ps-bg" rows={2} value={form.background} onChange={(e) => setForm({ ...form, background: e.target.value })} className={field} /></div>
          <div><label htmlFor="ps-url" className="text-xs text-muted-foreground">Profile URL</label>
            <input id="ps-url" value={form.profile_url} onChange={(e) => setForm({ ...form, profile_url: e.target.value })} className={field} /></div>
          <label className="text-sm flex items-center gap-2 mt-5">
            <input type="checkbox" checked={form.is_founder} onChange={(e) => setForm({ ...form, is_founder: e.target.checked })} /> Founder
          </label>
          <div className="sm:col-span-2"><label htmlFor="ps-notes" className="text-xs text-muted-foreground">Notes</label>
            <textarea id="ps-notes" rows={2} value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} className={field} /></div>
          <div className="sm:col-span-2 flex gap-2">
            <Button type="submit" size="sm" disabled={busy}>{editing === "new" ? "Add" : "Save"}</Button>
            <Button type="button" size="sm" variant="outline" onClick={() => setEditing(null)}>Cancel</Button>
          </div>
        </form>
      )}
      {msg && <p role="status" className="text-sm text-muted-foreground">{msg}</p>}
    </section>
  );
}
