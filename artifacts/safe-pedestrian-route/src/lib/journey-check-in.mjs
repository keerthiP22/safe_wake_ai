export const JOURNEY_CHECK_IN_INTERVALS_MINUTES = Object.freeze([5, 10, 15, 20]);
export const DEFAULT_JOURNEY_CHECK_IN_INTERVAL_MINUTES = 10;
export const JOURNEY_CHECK_IN_RESPONSE_WINDOW_MS = 2 * 60 * 1000;

function isValidTimestamp(value) {
  return Number.isFinite(value) && value >= 0;
}

export function isJourneyCheckInInterval(value) {
  return JOURNEY_CHECK_IN_INTERVALS_MINUTES.includes(Number(value));
}

export function createJourneyCheckInState(
  intervalMinutes = DEFAULT_JOURNEY_CHECK_IN_INTERVAL_MINUTES,
  now = Date.now(),
  active = true,
) {
  const normalizedInterval = isJourneyCheckInInterval(intervalMinutes)
    ? Number(intervalMinutes)
    : DEFAULT_JOURNEY_CHECK_IN_INTERVAL_MINUTES;
  const startedAt = isValidTimestamp(now) ? now : Date.now();

  return {
    intervalMinutes: normalizedInterval,
    status: "waiting",
    lastConfirmedAt: startedAt,
    nextDueAt: startedAt + normalizedInterval * 60_000,
    promptedAt: null,
    responseDeadlineAt: null,
    pausedAt: active ? null : startedAt,
    missedCount: 0,
  };
}

export function setJourneyCheckInInterval(state, intervalMinutes, now = Date.now()) {
  if (!state || !isJourneyCheckInInterval(intervalMinutes) || state.status !== "waiting" || !isValidTimestamp(now)) {
    return state;
  }

  return {
    ...state,
    intervalMinutes: Number(intervalMinutes),
    nextDueAt: now + Number(intervalMinutes) * 60_000,
  };
}

export function advanceJourneyCheckIn(state, now = Date.now()) {
  if (!state || !isValidTimestamp(now) || state.pausedAt !== null) {
    return { state, event: null };
  }

  if (state.status === "waiting" && now >= state.nextDueAt) {
    const promptedAt = state.nextDueAt;
    return {
      state: {
        ...state,
        status: "due",
        promptedAt,
        responseDeadlineAt: promptedAt + JOURNEY_CHECK_IN_RESPONSE_WINDOW_MS,
      },
      event: "check_in_due",
    };
  }

  if (state.status === "due" && state.responseDeadlineAt !== null && now >= state.responseDeadlineAt) {
    return {
      state: {
        ...state,
        status: "overdue",
        missedCount: state.missedCount + 1,
      },
      event: "check_in_overdue",
    };
  }

  return { state, event: null };
}

export function confirmJourneyCheckIn(state, now = Date.now()) {
  if (!state || !["due", "overdue"].includes(state.status) || !isValidTimestamp(now)) {
    return state;
  }

  return {
    ...state,
    status: "waiting",
    lastConfirmedAt: now,
    nextDueAt: now + state.intervalMinutes * 60_000,
    promptedAt: null,
    responseDeadlineAt: null,
  };
}

export function pauseJourneyCheckIn(state, now = Date.now()) {
  if (!state || state.pausedAt !== null || !isValidTimestamp(now)) return state;
  return { ...state, pausedAt: now };
}

export function resumeJourneyCheckIn(state, now = Date.now()) {
  if (!state || state.pausedAt === null || !isValidTimestamp(now)) return state;
  const pausedDuration = Math.max(0, now - state.pausedAt);

  return {
    ...state,
    nextDueAt: state.nextDueAt + pausedDuration,
    promptedAt: state.promptedAt === null ? null : state.promptedAt + pausedDuration,
    responseDeadlineAt: state.responseDeadlineAt === null ? null : state.responseDeadlineAt + pausedDuration,
    pausedAt: null,
  };
}
