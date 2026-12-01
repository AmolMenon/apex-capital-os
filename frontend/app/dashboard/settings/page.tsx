"use client";

import { useAuth } from "@/context/AuthContext";
import { NotYetAvailable } from "@/components/NotYetAvailable";

// Phase 0: previously displayed a hard-coded "founder@acmecorp.com" account with
// buttons that did nothing. Shows the signed-in account from /api/v1/auth/me.
export default function SettingsPage() {
  const { user } = useAuth();
  return (
    <div className="max-w-3xl space-y-8">
      <h1 className="text-3xl font-semibold tracking-tight">Settings</h1>
      <section aria-labelledby="account" className="space-y-2">
        <h2 id="account" className="text-lg font-medium">Account</h2>
        <dl className="grid grid-cols-[8rem_1fr] gap-y-2 text-sm">
          <dt className="text-muted-foreground">Name</dt><dd>{user?.name}</dd>
          <dt className="text-muted-foreground">Email</dt><dd>{user?.email}</dd>
          <dt className="text-muted-foreground">Role</dt><dd>{user?.role}</dd>
        </dl>
      </section>
      <NotYetAvailable title="Fund, team, connector and model settings are not available yet">
        <p>Fund mandates, team management, data connectors and model policy are planned for roadmap phases P1, P5 and P8.</p>
      </NotYetAvailable>
    </div>
  );
}
