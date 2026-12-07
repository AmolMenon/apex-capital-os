"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { errorMessage } from "@/lib/apiClient";
import { ErrorNotice } from "@/components/NotYetAvailable";
import { TaskService, type TaskRow } from "@/services/workspace";

/** Tasks and information requests across every deal the user can see (open items only). */
export default function TasksPage() {
  const [mine, setMine] = useState(true);
  const [items, setItems] = useState<TaskRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    TaskService.inbox(mine)
      .then((r) => { if (!cancelled) { setItems(r.items); setError(null); } })
      .catch((e) => { if (!cancelled) setError(errorMessage(e, "Could not load tasks.")); });
    return () => { cancelled = true; };
  }, [mine]);

  return (
    <div className="max-w-5xl space-y-6">
      <header className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold tracking-tight">Tasks and information requests</h1>
        <label className="text-sm flex items-center gap-2">
          <input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Assigned to me
        </label>
      </header>
      {error && <ErrorNotice message={error} />}
      {items && items.length === 0 && <p className="text-sm text-muted-foreground">No open tasks.</p>}
      {items && items.length > 0 && (
        <table className="w-full text-sm border border-border/50">
          <thead className="bg-secondary/30 text-left text-muted-foreground">
            <tr><th className="px-3 py-2">Task</th><th className="px-3 py-2">Deal</th><th className="px-3 py-2">Status</th><th className="px-3 py-2">Assignee</th><th className="px-3 py-2">Due</th></tr>
          </thead>
          <tbody className="divide-y divide-border/50">
            {items.map((t) => (
              <tr key={t.id}>
                <td className="px-3 py-2"><div className="font-medium">{t.title}</div><div className="text-xs text-muted-foreground">{t.kind.replace("_", " ")}{t.workstream ? ` · ${t.workstream}` : ""}{t.priority ? ` · ${t.priority}` : ""}</div></td>
                <td className="px-3 py-2"><Link className="underline" href={`/dashboard/deals/${t.decision_id}`}>{t.company_name}</Link></td>
                <td className="px-3 py-2">{t.status}</td>
                <td className="px-3 py-2">{t.assignee?.name ?? "—"}</td>
                <td className={`px-3 py-2 ${t.overdue ? "text-red-700 font-medium" : ""}`}>{t.due_date ?? "—"}{t.overdue ? " (overdue)" : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
