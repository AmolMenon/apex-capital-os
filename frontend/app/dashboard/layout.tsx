"use client";

import { useEffect } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Home, Target, ListChecks, Settings, LogOut } from "lucide-react";
import { cn } from "@/lib/utils";
import { useAuth } from "@/context/AuthContext";

// Portfolio and Memory are not in the navigation: neither has a data model, API or defined workflow yet.
// Their routes remain as labelled placeholders (see docs/ANALYST_SCREENS.md).
const navItems = [
  { name: "Briefing", href: "/dashboard", icon: Home },
  { name: "Deals", href: "/dashboard/deals", icon: Target },
  { name: "Tasks", href: "/dashboard/tasks", icon: ListChecks },
  { name: "Settings", href: "/dashboard/settings", icon: Settings },
];

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const { user, isLoading, logout } = useAuth();

  useEffect(() => {
    if (!isLoading && !user) router.replace("/login");
  }, [isLoading, user, router]);

  if (isLoading || !user) {
    return (
      <div className="flex h-screen items-center justify-center text-sm text-muted-foreground" role="status">
        Loading…
      </div>
    );
  }

  return (
    <div className="flex h-screen overflow-hidden bg-background">
      <aside className="w-64 flex-shrink-0 border-r border-border/50 bg-background flex flex-col">
        <div className="px-4 py-5 flex items-center gap-3">
          <div className="w-6 h-6 rounded bg-primary text-primary-foreground flex items-center justify-center font-bold text-[10px]" aria-hidden="true">
            A
          </div>
          <div className="flex flex-col">
            <span className="font-semibold text-sm tracking-tight text-foreground">Apex Capital OS</span>
            <span className="text-[11px] text-muted-foreground">Diligence workspace</span>
          </div>
        </div>

        <nav className="flex-1 px-3 space-y-1 overflow-y-auto mt-2" aria-label="Main">
          {navItems.map((item) => {
            const isActive = item.href === "/dashboard" ? pathname === "/dashboard" : pathname.startsWith(item.href);
            return (
              <Link
                key={item.name}
                href={item.href}
                aria-current={isActive ? "page" : undefined}
                className={cn(
                  "flex items-center gap-3 px-3 py-2 rounded-md text-[13px] font-medium transition-colors",
                  isActive ? "bg-secondary text-foreground" : "text-muted-foreground hover:bg-secondary/50 hover:text-foreground",
                )}
              >
                <item.icon className={cn("w-4 h-4", isActive ? "text-foreground" : "text-muted-foreground")} strokeWidth={isActive ? 2.5 : 2} aria-hidden="true" />
                {item.name}
              </Link>
            );
          })}
        </nav>

        <div className="p-4 border-t border-border/50 space-y-2">
          <div className="px-3 text-[13px]">
            <div className="font-medium text-foreground truncate">{user.name}</div>
            <div className="text-[11px] text-muted-foreground truncate">
              {user.email} · {user.role}
            </div>
          </div>
          <button
            type="button"
            onClick={logout}
            className="w-full flex items-center gap-2 px-3 py-2 rounded-md text-[13px] font-medium text-muted-foreground hover:bg-secondary/50 hover:text-foreground transition-colors"
          >
            <LogOut className="w-4 h-4" aria-hidden="true" />
            Sign out
          </button>
        </div>
      </aside>

      <main className="flex-1 flex flex-col min-w-0 overflow-y-auto bg-background p-8">{children}</main>
    </div>
  );
}
