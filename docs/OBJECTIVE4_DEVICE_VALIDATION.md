# Objective 4 — Real-device validation checklist

**Execution status: NOT RUN — requires physical iOS and Android devices.**

This checklist is intentionally separate from GitHub Actions. Passing Node tests, TypeScript checks, and a production build does not verify browser permission prompts, GPS hardware accuracy, device share sheets, dialler handling, or behavior while the screen is locked.

## Safety rules for the test

- Test only in a familiar, low-risk area during daylight with a second person present.
- Do not walk into traffic, enter unfamiliar areas, or deliberately create a risky situation to test a safety feature.
- Do not place a real emergency call during validation. Confirm the emergency link target only; never press the final call confirmation.
- Use a test recipient/account for sharing. Verify the message content before sending.
- Do not treat a stationary phone, a missed check-in, or a GPS gap as proof of danger.

## Device matrix

| Device / browser | Version | Test date | Tester | Result |
|---|---|---|---|---|
| iPhone / Safari | Fill in | Fill in | Fill in | NOT RUN |
| Android / Chrome | Fill in | Fill in | Fill in | NOT RUN |

## Test cases

| ID | Scenario | Steps | Expected result | Result / notes |
|---|---|---|---|---|
| MOB-01 | Location permission granted | Open SafeWalk over HTTPS, grant location permission, start a route | GPS status changes from acquiring to tracking or progress-not-updated; coordinates appear only after a valid fix | NOT RUN |
| MOB-02 | Location permission denied | Deny browser location permission and attempt journey start | UI shows permission denied / paused state; no false live location is shown | NOT RUN |
| MOB-03 | Journey start and progress | Start a route and walk a short, safe section with the phone carried normally | Progress advances only on accepted, sufficiently accurate GPS fixes | NOT RUN |
| MOB-04 | Pause and resume | Pause, wait, resume | GPS watcher stops while paused and reacquires after resume; paused time is excluded from active duration | NOT RUN |
| MOB-05 | Route deviation | In a safe test area, simulate or observe a location sufficiently far from the selected route for several accurate readings | First readings show suspected; repeated readings confirm deviation; a single noisy/low-accuracy point must not confirm it | NOT RUN |
| MOB-06 | Reroute | From a confirmed deviation, request recalculation | Alternative navigable route is selected; destination and journey start time are preserved; route history is updated | NOT RUN |
| MOB-07 | Check-in | Set a short test interval, wait for prompt, confirm | Check-in resets; pause/resume shifts the timer; overdue prompt does not claim the user is in danger or notify anyone | NOT RUN |
| MOB-08 | SOS fresh GPS | Open SOS review with a fix less than 30 seconds old and accuracy within 30 m | Shows fresh status, coordinates, timestamp, accuracy and map preview | NOT RUN |
| MOB-09 | SOS stale / inaccurate GPS | Pause or wait until the last fix ages beyond 30 seconds, or test with weak accuracy | Location is explicitly labelled last-known/stale or low-accuracy; never presented as live or precise | NOT RUN |
| MOB-10 | Copy / share SOS | Copy the location message; use the native share sheet with a test recipient | Message includes coordinates, map link, fix age, timestamp, accuracy and destination; share only occurs after user action | NOT RUN |
| MOB-11 | Emergency dialler link | Inspect the SOS link target and verify it is `tel:112`; do not confirm a call | Device opens its dialler where supported; SafeWalk does not claim dispatch or auto-call | NOT RUN |
| MOB-12 | Journey summary | End a journey after progress and (optionally) a reroute | Summary reports estimated GPS-projected distance, active time, wall-clock elapsed time, route history and final GPS quality | NOT RUN |
| MOB-13 | Summary export | Download the text summary | A local `.txt` file contains the same displayed metrics and accuracy caveats | NOT RUN |
| MOB-14 | Refresh / restoration | Refresh while a journey is active, then inspect and explicitly resume | Journey is restored paused; GPS coordinates are not restored; user must resume to reacquire GPS | NOT RUN |
| MOB-15 | Background / screen lock | With a test walk and second person present, background the browser or lock the phone | Record what actually happens; do not claim continuous tracking. On return, any stale or missing GPS fix is labelled honestly | NOT RUN |

## Release gate

Do not describe Objective 4 as field-tested until MOB-01 through MOB-15 have been completed and the device/browser versions, dates, and observed results have been recorded. Any failure involving stale location labelling, route recalculation, check-in state, SOS sharing, or summary accuracy blocks a safety-readiness claim.

## Known limitations to verify, not conceal

- Browser geolocation generally depends on page, permission, OS power and browser lifecycle; SafeWalk has no guaranteed background tracking.
- The share action opens an OS/browser share interface. SafeWalk cannot prove that a recipient received or read the message.
- The emergency link only launches a dialler where supported. SafeWalk does not dispatch services.
- Route deviation is a GPS-distance heuristic. Urban canyons, multipath, poor satellite visibility and map geometry errors can create false or missed deviation alerts.
- Route distance is derived from accepted projections along route geometry, not an independent odometer.
