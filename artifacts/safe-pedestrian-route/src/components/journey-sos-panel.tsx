import { useEffect, useState } from "react";
import type { JourneyFix, JourneyRoute } from "@/lib/journey.mjs";
import { createJourneySOSSharePayload } from "@/lib/journey-sos.mjs";

type JourneySOSPanelProps = {
  active: boolean;
  fix: JourneyFix | null;
  destination: JourneyRoute["destination"] | null | undefined;
};

async function copyText(text: string) {
  if (navigator.clipboard?.writeText && window.isSecureContext) {
    await navigator.clipboard.writeText(text);
    return;
  }

  const field = document.createElement("textarea");
  field.value = text;
  field.setAttribute("readonly", "");
  field.style.position = "fixed";
  field.style.opacity = "0";
  document.body.appendChild(field);
  field.select();
  const copied = document.execCommand("copy");
  field.remove();
  if (!copied) throw new Error("Clipboard access is unavailable. Use your device's share option instead.");
}

export function JourneySOSPanel({ active, fix, destination }: JourneySOSPanelProps) {
  const [expanded, setExpanded] = useState(false);
  const [now, setNow] = useState(Date.now());
  const [feedback, setFeedback] = useState("");

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  const payload = createJourneySOSSharePayload(fix, destination, now);

  const copyLocation = async () => {
    if (!payload.message) return;
    try {
      await copyText(payload.message);
      setFeedback("Location message copied. Send it to someone you trust.");
    } catch (error) {
      setFeedback((error as Error).message || "Could not copy the location message.");
    }
  };

  const shareLocation = async () => {
    if (!payload.message) return;
    if (typeof navigator.share !== "function") {
      await copyLocation();
      return;
    }

    try {
      await navigator.share({
        title: "SafeWalk AI — SOS location",
        text: payload.message,
      });
      setFeedback("Share sheet opened. Check that you selected the intended person or app.");
    } catch (error) {
      if ((error as Error).name === "AbortError") {
        setFeedback("Share cancelled. Nothing was sent.");
        return;
      }
      try {
        await copyText(payload.message);
        setFeedback("The share action was unavailable, so the location message was copied instead.");
      } catch {
        setFeedback("Sharing failed and clipboard access is unavailable. You can still call 112.");
      }
    }
  };

  const statusText = payload.status === "fresh"
    ? "Fresh GPS fix"
    : payload.status === "stale"
      ? "Last known location — stale"
      : payload.status === "low_accuracy"
        ? "Low GPS accuracy"
        : "No usable GPS fix";

  return (
    <section aria-label="SOS and emergency location sharing" className="mt-4 rounded-2xl border border-red-200 bg-red-50/80 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-xs font-bold uppercase tracking-[0.14em] text-red-800">SOS / emergency access</p>
          <h4 className="mt-1 text-base font-bold text-slate-950">Need help?</h4>
          <p className="mt-1 max-w-2xl text-xs leading-5 text-slate-700">
            Call emergency services or deliberately share your last GPS position with a person you choose.
          </p>
        </div>
        <span className="rounded-full bg-white px-3 py-1 text-xs font-semibold text-slate-700">
          {active ? "Journey active" : "Journey paused"}
        </span>
      </div>

      <div className="mt-3 flex flex-wrap gap-2">
        <a
          href="tel:112"
          className="inline-flex min-h-10 items-center justify-center rounded-xl bg-red-800 px-4 py-2 text-sm font-bold text-white hover:bg-red-900"
          aria-label="Call India's emergency number 112"
        >
          Call 112
        </a>
        <button
          type="button"
          onClick={() => {
            setExpanded((current) => !current);
            setFeedback("");
          }}
          className="inline-flex min-h-10 items-center justify-center rounded-xl border border-red-300 bg-white px-4 py-2 text-sm font-semibold text-red-900 hover:bg-red-100"
          aria-expanded={expanded}
        >
          {expanded ? "Hide location sharing" : "Review SOS location"}
        </button>
      </div>

      {expanded && (
        <div className="mt-3 rounded-xl border border-red-200 bg-white p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-sm font-bold text-slate-900">Location details</p>
            <span className={`rounded-full px-2.5 py-1 text-[11px] font-bold ${payload.status === "fresh" ? "bg-emerald-100 text-emerald-900" : "bg-amber-100 text-amber-950"}`}>
              {statusText}
            </span>
          </div>

          {payload.status === "unavailable" ? (
            <p role="status" className="mt-2 text-sm leading-5 text-slate-700">
              {payload.reason} No current coordinates will be included. Resume GPS tracking to obtain a new fix.
            </p>
          ) : (
            <>
              <p className="mt-2 text-xs leading-5 text-slate-700">{payload.reason}</p>
              <p className="mt-2 break-all font-mono text-xs text-slate-800">
                {fix?.latitude.toFixed(6)}, {fix?.longitude.toFixed(6)}
              </p>
              <p className="mt-1 text-xs text-slate-600">
                Accuracy: {payload.accuracyM === null ? "not reported" : `±${Math.round(payload.accuracyM)} m`}
                {" · "}Recorded: {fix ? new Date(fix.timestamp).toLocaleString() : "unknown"}
                {" · "}Age: {payload.ageMs === null ? "unknown" : `${Math.round(payload.ageMs / 1000)} sec`}
              </p>
              {payload.mapUrl && (
                <a href={payload.mapUrl} target="_blank" rel="noreferrer" className="mt-2 inline-block text-xs font-semibold text-blue-800 underline">
                  Preview position on map
                </a>
              )}
            </>
          )}

          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={copyLocation}
              disabled={!payload.message}
              className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-bold text-slate-800 disabled:cursor-not-allowed disabled:opacity-50"
            >
              Copy location message
            </button>
            <button
              type="button"
              onClick={shareLocation}
              disabled={!payload.message}
              className="rounded-lg bg-red-800 px-3 py-2 text-xs font-bold text-white hover:bg-red-900 disabled:cursor-not-allowed disabled:opacity-50"
            >
              Share location
            </button>
          </div>
          {feedback && <p role="status" aria-live="polite" className="mt-2 text-xs font-medium text-slate-700">{feedback}</p>}
          <p className="mt-3 text-[11px] leading-4 text-slate-600">
            Sharing happens only after you press a button and choose an app or recipient. SafeWalk does not send this location to a server, notify contacts, or dispatch emergency services. A stale or low-accuracy fix is clearly labelled; it is not live tracking.
          </p>
        </div>
      )}

      <p className="mt-3 text-[11px] leading-4 text-red-900">
        The 112 link opens your device's dialler where supported; you must confirm the call. Use it for genuine emergencies.
      </p>
    </section>
  );
}

export default JourneySOSPanel;
