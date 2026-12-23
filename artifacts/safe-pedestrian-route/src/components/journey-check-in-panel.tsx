import { useEffect, useState } from "react";
import {
  DEFAULT_JOURNEY_CHECK_IN_INTERVAL_MINUTES,
  JOURNEY_CHECK_IN_INTERVALS_MINUTES,
  advanceJourneyCheckIn,
  confirmJourneyCheckIn,
  createJourneyCheckInState,
  pauseJourneyCheckIn,
  resumeJourneyCheckIn,
  setJourneyCheckInInterval,
} from "@/lib/journey-check-in.mjs";

type JourneyCheckInPanelProps = {
  active: boolean;
  onFindHelp?: () => void;
};

function formatCountdown(milliseconds: number): string {
  const totalSeconds = Math.max(0, Math.ceil(milliseconds / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`;
}

export function JourneyCheckInPanel({ active, onFindHelp }: JourneyCheckInPanelProps) {
  const [checkIn, setCheckIn] = useState(() =>
    createJourneyCheckInState(DEFAULT_JOURNEY_CHECK_IN_INTERVAL_MINUTES, Date.now(), active),
  );
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    const timestamp = Date.now();
    setNow(timestamp);
    setCheckIn((current) =>
      active
        ? resumeJourneyCheckIn(current, timestamp)
        : pauseJourneyCheckIn(current, timestamp),
    );
  }, [active]);

  useEffect(() => {
    if (!active) return undefined;
    const timer = window.setInterval(() => {
      const timestamp = Date.now();
      setNow(timestamp);
      setCheckIn((current) => advanceJourneyCheckIn(current, timestamp).state);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [active]);

  const waitingCountdown = checkIn.nextDueAt - now;
  const responseCountdown = (checkIn.responseDeadlineAt ?? now) - now;

  const updateInterval = (event: React.ChangeEvent<HTMLSelectElement>) => {
    const intervalMinutes = Number(event.target.value);
    const timestamp = Date.now();
    setNow(timestamp);
    setCheckIn((current) => setJourneyCheckInInterval(current, intervalMinutes, timestamp));
  };

  const confirmStatus = () => {
    const timestamp = Date.now();
    setNow(timestamp);
    setCheckIn((current) => confirmJourneyCheckIn(current, timestamp));
  };

  return (
    <section
      aria-label="Journey check-ins"
      className="mt-4 rounded-2xl border border-sky-200 bg-sky-50/70 p-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-xs font-bold uppercase tracking-[0.14em] text-sky-800">
            Personal check-in
          </p>
          <h4 className="mt-1 text-base font-bold text-slate-900">Are you okay?</h4>
          <p className="mt-1 text-xs leading-5 text-slate-700">
            A reminder for you to confirm your status during the walk.
          </p>
        </div>
        <span className="rounded-full bg-white px-3 py-1 text-xs font-semibold text-slate-700">
          {checkIn.intervalMinutes}-minute interval
        </span>
      </div>

      <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-end">
        <label className="grid flex-1 gap-1 text-xs font-semibold text-slate-700">
          Remind me every
          <select
            value={checkIn.intervalMinutes}
            disabled={!active || checkIn.status !== "waiting"}
            onChange={updateInterval}
            className="h-10 rounded-xl border border-sky-200 bg-white px-3 text-sm font-medium text-slate-900 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {JOURNEY_CHECK_IN_INTERVALS_MINUTES.map((minutes) => (
              <option key={minutes} value={minutes}>{minutes} minutes</option>
            ))}
          </select>
        </label>
        {active && checkIn.status === "waiting" && (
          <div className="rounded-xl bg-white px-3 py-2 text-sm text-slate-700">
            Next check-in in <strong className="tabular-nums">{formatCountdown(waitingCountdown)}</strong>
          </div>
        )}
      </div>

      {!active && (
        <p role="status" className="mt-3 rounded-xl bg-white p-3 text-sm text-slate-700">
          Check-in timer paused with your journey. It will resume when you resume walking.
        </p>
      )}

      {active && checkIn.status === "due" && (
        <div role="status" aria-live="polite" className="mt-3 rounded-xl border border-amber-300 bg-amber-50 p-3">
          <p className="text-sm font-bold text-amber-950">Time for a check-in.</p>
          <p className="mt-1 text-xs leading-5 text-amber-900">
            Please confirm you're okay. This reminder becomes overdue after two minutes.
          </p>
          <p className="mt-2 text-xs font-semibold text-amber-900">
            Response window: {formatCountdown(responseCountdown)}
          </p>
          <button
            type="button"
            onClick={confirmStatus}
            className="mt-3 rounded-lg bg-sky-800 px-3 py-2 text-xs font-bold text-white hover:bg-sky-900"
          >
            I'm okay — continue
          </button>
        </div>
      )}

      {active && checkIn.status === "overdue" && (
        <div role="alert" className="mt-3 rounded-xl border border-red-300 bg-red-50 p-3">
          <p className="text-sm font-bold text-red-950">Your check-in is overdue.</p>
          <p className="mt-1 text-xs leading-5 text-red-900">
            SafeWalk has not received your confirmation in this page. This does not establish that you're in danger.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={confirmStatus}
              className="rounded-lg bg-sky-800 px-3 py-2 text-xs font-bold text-white hover:bg-sky-900"
            >
              I'm okay — continue
            </button>
            {onFindHelp && (
              <button
                type="button"
                onClick={onFindHelp}
                className="rounded-lg border border-red-300 bg-white px-3 py-2 text-xs font-bold text-red-900 hover:bg-red-100"
              >
                Find nearby help
              </button>
            )}
          </div>
        </div>
      )}

      {checkIn.missedCount > 0 && (
        <p className="mt-2 text-[11px] text-slate-600">
          Overdue check-ins during this active page session: {checkIn.missedCount}
        </p>
      )}
      <p className="mt-3 text-[11px] leading-4 text-slate-600">
        Check-ins run only while this page is open and the journey is active. No SMS, contacts, police or emergency services are notified automatically.
      </p>
    </section>
  );
}

export default JourneyCheckInPanel;
