import { NotYetAvailable } from "@/components/NotYetAvailable";

// Phase 0: previously showed a fabricated "Omni AI" IC transcript and a search
// box with no handler. There is no institutional-memory API yet.
export default function MemoryPage() {
  return (
    <div className="max-w-4xl space-y-6">
      <h1 className="text-3xl font-semibold tracking-tight">Institutional memory</h1>
      <NotYetAvailable title="Institutional memory search is not available yet">
        <p>Past decisions recorded on deals are visible on each deal page. Cross-deal search and outcome tracking are planned (roadmap P7 and P9).</p>
      </NotYetAvailable>
    </div>
  );
}
