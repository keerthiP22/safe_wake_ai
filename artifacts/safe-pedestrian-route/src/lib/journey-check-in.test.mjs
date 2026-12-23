import test from "node:test";
import assert from "node:assert/strict";
import {
  JOURNEY_CHECK_IN_RESPONSE_WINDOW_MS,
  advanceJourneyCheckIn,
  confirmJourneyCheckIn,
  createJourneyCheckInState,
  pauseJourneyCheckIn,
  resumeJourneyCheckIn,
  setJourneyCheckInInterval,
} from "./journey-check-in.mjs";

test("check-in starts with a configurable 10-minute default", () => {
  const state = createJourneyCheckInState(undefined, 1_000);
  assert.equal(state.status, "waiting");
  assert.equal(state.intervalMinutes, 10);
  assert.equal(state.nextDueAt, 601_000);
  assert.equal(state.pausedAt, null);
});

test("user can select a supported interval before the next prompt", () => {
  const initial = createJourneyCheckInState(10, 10_000);
  const updated = setJourneyCheckInInterval(initial, 5, 20_000);
  assert.equal(updated.intervalMinutes, 5);
  assert.equal(updated.nextDueAt, 320_000);
  assert.equal(setJourneyCheckInInterval(initial, 7, 20_000), initial);
});

test("check-in becomes due at the scheduled time, not before", () => {
  const state = createJourneyCheckInState(5, 100_000);
  assert.equal(advanceJourneyCheckIn(state, 399_999).state.status, "waiting");
  const due = advanceJourneyCheckIn(state, 400_000);
  assert.equal(due.state.status, "due");
  assert.equal(due.event, "check_in_due");
  assert.equal(due.state.responseDeadlineAt, 520_000);
});

test("missed prompt becomes overdue once after the two-minute response window", () => {
  const state = createJourneyCheckInState(5, 100_000);
  const due = advanceJourneyCheckIn(state, 400_000).state;
  assert.equal(advanceJourneyCheckIn(due, due.responseDeadlineAt - 1).state.status, "due");
  const overdue = advanceJourneyCheckIn(due, due.responseDeadlineAt);
  assert.equal(overdue.state.status, "overdue");
  assert.equal(overdue.event, "check_in_overdue");
  assert.equal(overdue.state.missedCount, 1);
  const repeated = advanceJourneyCheckIn(overdue.state, due.responseDeadlineAt + 60_000);
  assert.equal(repeated.event, null);
  assert.equal(repeated.state.missedCount, 1);
  assert.equal(JOURNEY_CHECK_IN_RESPONSE_WINDOW_MS, 120_000);
});

test("confirming a due or overdue check-in resets the countdown", () => {
  const initial = createJourneyCheckInState(5, 100_000);
  const due = advanceJourneyCheckIn(initial, 400_000).state;
  const confirmed = confirmJourneyCheckIn(due, 450_000);
  assert.equal(confirmed.status, "waiting");
  assert.equal(confirmed.lastConfirmedAt, 450_000);
  assert.equal(confirmed.nextDueAt, 750_000);
  assert.equal(confirmed.promptedAt, null);
  assert.equal(confirmed.responseDeadlineAt, null);
  assert.equal(confirmJourneyCheckIn(initial, 450_000), initial);
});

test("pausing freezes the countdown and resuming shifts the due time", () => {
  const initial = createJourneyCheckInState(5, 100_000);
  const paused = pauseJourneyCheckIn(initial, 200_000);
  const unchanged = advanceJourneyCheckIn(paused, 900_000);
  assert.equal(unchanged.state, paused);
  const resumed = resumeJourneyCheckIn(paused, 900_000);
  assert.equal(resumed.pausedAt, null);
  assert.equal(resumed.nextDueAt, initial.nextDueAt + 700_000);
});

test("pausing during a due prompt preserves its response window", () => {
  const initial = createJourneyCheckInState(5, 100_000);
  const due = advanceJourneyCheckIn(initial, 400_000).state;
  const paused = pauseJourneyCheckIn(due, 420_000);
  const resumed = resumeJourneyCheckIn(paused, 720_000);
  assert.equal(resumed.status, "due");
  assert.equal(resumed.promptedAt, due.promptedAt + 300_000);
  assert.equal(resumed.responseDeadlineAt, due.responseDeadlineAt + 300_000);
});

test("a journey restored as paused starts its timer only after resume", () => {
  const restored = createJourneyCheckInState(10, 1_000, false);
  assert.notEqual(restored.pausedAt, null);
  const resumed = resumeJourneyCheckIn(restored, 301_000);
  assert.equal(resumed.nextDueAt, 901_000);
  assert.equal(resumed.pausedAt, null);
});
