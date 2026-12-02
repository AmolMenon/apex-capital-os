import { NotYetAvailable } from "@/components/NotYetAvailable";

// Phase 0: previously showed a fabricated portfolio ("24 portfolio companies",
// Acme Corp / Globex / Initech). There is no portfolio data model or API yet.
export default function PortfolioPage() {
  return (
    <div className="max-w-4xl space-y-6">
      <h1 className="text-3xl font-semibold tracking-tight">Portfolio</h1>
      <NotYetAvailable title="Portfolio monitoring is not available yet">
        <p>There is no portfolio data in Apex yet. Portfolio companies and fund construction arrive with the fund data model (roadmap P1 and P5).</p>
      </NotYetAvailable>
    </div>
  );
}
