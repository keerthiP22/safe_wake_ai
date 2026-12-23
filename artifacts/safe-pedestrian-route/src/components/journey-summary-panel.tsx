import type { JourneySummary } from "@/lib/journey-summary.mjs";
import { formatJourneySummaryText } from "@/lib/journey-summary.mjs";

type JourneySummaryPanelProps = {
  summary: JourneySummary;
  onDismiss: () => void;
};

function formatDuration(milliseconds: number) {
  const totalSeconds = Math.floor(Math.max(0, milliseconds) / 1000);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  if (hours) return `${hours}h ${minutes}m ${seconds}s`;
  if (minutes) return `${minutes}m ${seconds}s`;
  return `${seconds}s`;
}

function formatDistance(meters: number) {
  return meters >= 1000 ? `${(meters / 1000).toFixed(2)} km` : `${Math.round(meters)} m`;
}

function downloadSummary(summary: JourneySummary) {
  const content = formatJourneySummaryText(summary);
  const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = `safewalk-journey-summary-${new Date(summary.endedAt).toISOString().replace(/[:.]/g, "-")}.txt`;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

export function JourneySummaryPanel({ summary, onDismiss }: JourneySummaryPanelProps) {
  return (
    <section aria-label="Completed journey summary" className="mt-4 rounded-2xl border border-emerald-200 bg-emerald-50/70 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-xs font-bold uppercase tracking-[0.14em] text-emerald-800">Journey completed</p>
          <h4 className="mt-1 text-base font-bold text-slate-950">Your walk summary</h4>
          <p className="mt-1 text-xs text-slate-700">{summary.destinationLabel}</p>
        </div>
        <span className="rounded-full bg-white px-3 py-1 text-xs font-semibold text-slate-700">
          {summary.rerouteCount} reroute{summary.rerouteCount === 1 ? "" : "s"}
        </span>
      </div>

      <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3">
        <div className="rounded-xl bg-white p-3">
          <span className="block text-[11px] text-slate-600">GPS-projected distance</span>
          <strong className="mt-1 block text-lg text-slate-950">{formatDistance(summary.distanceTravelledM)}</strong>
        </div>
        <div className="rounded-xl bg-white p-3">
          <span className="block text-[11px] text-slate-600">Active journey time</span>
          <strong className="mt-1 block text-lg text-slate-950">{formatDuration(summary.activeDurationMs)}</strong>
          <span className="block text-[10px] text-slate-500">Pauses excluded</span>
        </div>
        <div className="rounded-xl bg-white p-3">
          <span className="block text-[11px] text-slate-600">Final route progress</span>
          <strong className="mt-1 block text-lg text-slate-950">{summary.currentRouteProgressPercent.toFixed(0)}%</strong>
        </div>
      </div>

      <div className="mt-3 rounded-xl bg-white p-3 text-xs text-slate-700">
        <p><strong>Routes used:</strong> {summary.routeIds.join(" → ")}</p>
        <p className="mt-1"><strong>Last GPS status:</strong> {summary.gpsStatus.replaceAll("_", " ")}</p>
        <p className="mt-1"><strong>Last fix:</strong> {summary.lastFixAt === null ? "Not available" : new Date(summary.lastFixAt).toLocaleString()}</p>
        <p className="mt-1"><strong>Last accuracy:</strong> {summary.lastFixAccuracyM === null ? "Not available" : `±${Math.round(summary.lastFixAccuracyM)} m`}</p>
        <p className="mt-1"><strong>Total elapsed time:</strong> {formatDuration(summary.wallClockElapsedMs)} (includes pauses and any time the journey was restored as paused)</p>
      </div>

      <p className="mt-3 text-[11px] leading-4 text-slate-600">
        Distance is estimated from accepted GPS projections along route geometry, not a raw odometer. Active time excludes explicit pauses but does not prove continuous walking. This summary stays in page memory unless you download it.
      </p>

      <div className="mt-3 flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => downloadSummary(summary)}
          className="rounded-lg bg-emerald-800 px-3 py-2 text-xs font-bold text-white hover:bg-emerald-900"
        >
          Download summary (.txt)
        </button>
        <button
          type="button"
          onClick={onDismiss}
          className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-800"
        >
          Dismiss summary
        </button>
      </div>
    </section>
  );
}

export default JourneySummaryPanel;
