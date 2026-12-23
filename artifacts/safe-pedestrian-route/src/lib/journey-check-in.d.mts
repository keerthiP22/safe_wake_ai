export type JourneyCheckInStatus = "waiting" | "due" | "overdue";

export type JourneyCheckInState = {
  intervalMinutes: number;
  status: JourneyCheckInStatus;
  lastConfirmedAt: number;
  nextDueAt: number;
  promptedAt: number | null;
  responseDeadlineAt: number | null;
  pausedAt: number | null;
  missedCount: number;
};

export const JOURNEY_CHECK_IN_INTERVALS_MINUTES: readonly number[];
export const DEFAULT_JOURNEY_CHECK_IN_INTERVAL_MINUTES: number;
export const JOURNEY_CHECK_IN_RESPONSE_WINDOW_MS: number;

export function isJourneyCheckInInterval(value: unknown): boolean;
export function createJourneyCheckInState(intervalMinutes?: number, now?: number, active?: boolean): JourneyCheckInState;
export function setJourneyCheckInInterval(state: JourneyCheckInState, intervalMinutes: number, now?: number): JourneyCheckInState;
export function advanceJourneyCheckIn(state: JourneyCheckInState, now?: number): { state: JourneyCheckInState; event: "check_in_due" | "check_in_overdue" | null };
export function confirmJourneyCheckIn(state: JourneyCheckInState, now?: number): JourneyCheckInState;
export function pauseJourneyCheckIn(state: JourneyCheckInState, now?: number): JourneyCheckInState;
export function resumeJourneyCheckIn(state: JourneyCheckInState, now?: number): JourneyCheckInState;
