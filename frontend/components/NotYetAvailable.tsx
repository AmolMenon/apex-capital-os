import { Info } from "lucide-react";

/**
 * Honest placeholder for capabilities that are planned but not built.
 * Replaces Phase-0-era mock content (fabricated companies, fake agent spinners).
 */
export function NotYetAvailable({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div role="status" className="rounded-lg border border-dashed border-border p-6 text-sm text-muted-foreground">
      <div className="flex items-center gap-2 font-medium text-foreground">
        <Info className="h-4 w-4" aria-hidden="true" />
        {title}
      </div>
      {children && <div className="mt-2 space-y-1">{children}</div>}
    </div>
  );
}

export function ErrorNotice({ message }: { message: string }) {
  return (
    <div role="alert" className="rounded-md border border-red-500/30 bg-red-500/10 p-4 text-sm text-red-400">
      {message}
    </div>
  );
}
