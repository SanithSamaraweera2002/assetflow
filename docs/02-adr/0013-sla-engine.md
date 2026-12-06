# ADR-0013: Business-hours SLA engine

**Status:** Accepted

## Context
SLA targets (e.g. P2 resolve in 8 business hours) must count only working time, respect holidays and time zones, and pause while a ticket is `waiting` on the requester.

## Options
Count wall-clock time (wrong), recompute from the event history on every read (slow, error-prone), or maintain a running clock with explicit segments.

## Decision
**Model**
- `business_calendars(id, tenant_id, tz, weekly_hours jsonb)` e.g. Mon–Fri 09:00–17:00 in `Asia/Colombo`; `holidays(calendar_id, date)`.
- `sla_policies(priority, response_minutes, resolution_minutes)`.
- Per ticket and per target (response, resolution): `sla_clocks(ticket_id, target, state, started_at, remaining_business_seconds, due_at, breached_at)`.

**Algorithm** (all storage in UTC, all calendar arithmetic in the calendar's zone using `zoneinfo`):
1. `add_business_seconds(start, n, calendar)`: iterate over calendar days beginning with `start`'s local date; for each day compute the list of working intervals (weekly rule minus holidays); skip the part before `start`; consume `min(n, interval_length)`; stop when `n` reaches 0. DST is handled because intervals are built from local wall-clock times converted to UTC per day. Complexity O(days spanned).
2. `business_seconds_between(a, b, calendar)`: the inverse, by summing interval overlaps.
3. **Start** clock at ticket creation (response) / triage (resolution): `remaining = target`, `due_at = add_business_seconds(now, remaining)`.
4. **Pause** (enter `waiting`): `remaining -= business_seconds_between(last_resume, now)`, `due_at = NULL`.
5. **Resume**: `due_at = add_business_seconds(now, remaining)`.
6. **Stop** at resolve/first response; breach is `now > due_at` at stop time or when the sweep finds it first.
7. **Breach sweep** every 30 seconds in the worker (breach time is recorded as `due_at`, not the sweep time): `WHERE state='running' AND due_at < now() AND breached_at IS NULL` using a partial index; emits `SlaBreached`. Priority change scales the remaining time in proportion to the new target (never below zero). The response clock stops at triage or the first public staff comment; the resolution clock starts at triage, pauses in `waiting`, stops at `resolved` and resumes if the ticket is reopened. Default targets (response/resolution, minutes): critical 15/240, high 60/480, medium 240/960, low 480/2400 on a Mon–Fri 09:00–17:00 UTC calendar, created per tenant on first use.

**Property-based tests (Hypothesis):** result is always inside working hours; `add(a, n)` is monotonic in `n`; `add(add(t, a), b) == add(t, a+b)`; `between(t, add(t, n)) == n`; pause→resume with no calendar time between leaves `due_at` unchanged; a pause spanning only non-working time does not change `remaining`; DST transition days and holiday boundaries covered by generated and fixed cases.

## Consequences
Deterministic, testable and cheap to read (`due_at` is a column). The sweep is the only time-driven component.

## Trade-offs
Per-ticket calendars are resolved from the requester's/team's calendar at start; changing a calendar later does not retroactively recompute open clocks (documented; admin "recompute" command exists). Multi-calendar shifts (follow-the-sun) are out of scope.
