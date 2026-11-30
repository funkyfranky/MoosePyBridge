# Conflict Simulation Milestones

This document defines the shortest path from the current MoosePyBridge
foundation to a mission-length conflict in which both coalitions select, attack,
capture, and defend strategic objectives. The deterministic rule engine comes
first. An LLM may later choose among the same validated proposals, but it must
not gain a separate execution path.

Detailed deferred work remains in [BACKLOG.md](BACKLOG.md). The milestones only
contain work required for the end-to-end conflict loop.

## Established foundation

The following capabilities are treated as the starting point rather than new
milestones:

- typed DCS/MOOSE snapshots and mission-scoped reset
- red, blue, and neutral strategic mission scope
- normalized theater data and verified strategic objectives
- coalition-private INTEL and mission-independent detection
- CAPTURE, DEFEND, weighted DESTROY, and runway-denial planning
- diplomacy, doctrine, strategic goal portfolios, and approval policy
- COMMANDER submission, AUFTRAG lifecycle monitoring, strategic assessment,
  audit, and explicit replanning
- one recurring bilateral rule-based conflict coordinator

## Milestone 1: Conflict-ready scenario contract

**Outcome:** A running mission can be declared ready or rejected before either
coalition makes a strategic decision.

**Status:** Completed and accepted against the live Caucasus mission. The
preflight reported the correct theater, three scoped territories, both
coalition force structures, 24 admitted objectives, and no blocking errors.
Blue's lack of a verified opposing SCENERY target remains a non-blocking data
coverage warning.

Required work:

1. Expose the active DCS theater ID and reject a mismatched theater profile.
2. Validate red, blue, and neutral strategic scope, including red/blue overlap.
3. Validate that both coalitions have a COMMANDER, an INTEL picture, and enough
   LEGION/COHORT capability for at least CAPTURE, DEFEND, and DESTROY.
4. Generate the admitted objective set with explicit owner, scope, strategic
   value, targetability, and DCS component evidence.
5. Produce one compact readiness report with blocking errors and non-blocking
   warnings.

Acceptance test:

- Start the Caucasus test mission and run one readiness script.
- It reports the active theater, scope, both force structures, and objective
  counts by coalition and kind.
- A deliberately missing COMMANDER, invalid territory overlap, or wrong theater
  profile blocks the conflict controller before any AUFTRAG is created.

Implementation entry points:

- `MooseBridgeClient.assess_conflict_readiness()` is the controller-independent
  preflight used by rule-based and future LLM decision sources.
- `ConflictReadinessReport.require_ready()` is the hard startup gate.
- `examples/sdk/check_conflict_readiness.py` is the editable live acceptance
  script.

## Milestone 2: Bilateral rule-based decisions

**Outcome:** Blue and red independently produce sensible, explainable goal
portfolios without executing them.

**Status:** Completed and accepted against the live Caucasus mission. Blue and
red independently selected feasible recommendations in two consecutive runs;
the second run created no duplicate goal, plan, or AUFTRAG. The SDK derives
policy-permitted actions, asks the operational planners to prove mission and
asset feasibility, ranks feasible candidates using independent urgency and
resolver-provided response estimates, and adds strategically known force
presence: an AIRWING raises the value of its exact home airbase, a BRIGADE of a
nearby verified military site, and a FLEET of a nearby verified maritime site.
This signal deliberately excludes current asset counts, readiness, and mission
assignments. The SDK reserves capacity within each proposed portfolio and
records stable selection or rejection reasons. Recommendation mode does not
mutate the production Objective, Goal, or Plan registries.

Required work:

1. Run the same bounded decision cycle for either coalition.
2. Derive CAPTURE, DEFEND, and DESTROY candidates from strategic state and each
   coalition's permitted information picture.
3. Rank candidates using relationship policy, doctrine, strategic value,
   current control, visible threat, feasibility, expected response, force
   presence, and uncertainty.
4. Suppress duplicate open goals and respect per-coalition concurrency and
   resource reservations.
5. Explain selected and deferred goals with stable reason codes and retain the
   decision in the audit.

Acceptance test:

- Start in `war` or declare war explicitly.
- Run one blue and one red cycle in recommendation mode.
- Each coalition selects at least one feasible goal when a valid candidate and
  suitable assets exist. Friendly, neutral-protected, out-of-scope, and unknown
  targets are rejected; valid plans that lack current assets are deferred with
  explicit shortfalls so a later cycle can reconsider them.
- Repeating the cycle does not create duplicate goals.

Implementation entry points:

- `MooseBridgeClient.recommend_strategic_portfolio()` evaluates one coalition
  against its own tactical picture.
- `MooseBridgeClient.recommend_bilateral_strategy()` refreshes coalition-private
  INTEL and returns both bounded portfolios from one mission generation.
- `StrategicDecisionConfig` owns concurrency, damage, defense-duration, and
  scoring policy.
- `examples/sdk/recommend_bilateral_strategy.py` is the editable live acceptance
  script.

Current deliberate policy limits:

- AIRBASE objectives may produce runway-denial recommendations, but AIRBASE and
  FARP capture require an associated OPSZONE control mechanism.
- Neutral infrastructure is protected.
- Friendly non-OPSZONE objectives do not yet produce defensive plans.
- Recommendation and execution remain separate until Milestone 3.

## Milestone 3: Autonomous two-sided conflict MVP

**Outcome:** Both coalition controllers can execute bounded strategic decisions
through MOOSE at the same time.

Required work:

1. Add a coordinator that schedules independent blue and red decision cycles
   with configurable cadence and concurrency limits.
2. Submit every approved mission through `MissionExecutionService` and the
   coalition COMMANDER; no controller may issue raw DCS tasking.
3. Keep coalition resource reservations independent and reconcile planned with
   actual MOOSE recruitment.
4. Define collision policy for opposing goals on the same objective. Competing
   CAPTURE/DEFEND goals are valid; duplicate same-coalition work is not.
5. Apply cooldowns after completion, failure, or blocking so an impossible goal
   cannot be resubmitted every cycle.

Implemented foundation:

- `MooseBridgeClient.activate_strategic_decision()` is the sole controlled
  transition from a selected recommendation to mission-scoped Objective, Goal,
  and Plan state. It refreshes current policy and force availability, rejects
  stale recommendations, reserves assets already held by active plans, and is
  idempotent within one recommendation cycle.
- A successful activation leaves the Goal active and the Plan validated. It
  deliberately creates no AUFTRAG.
- `examples/sdk/activate_bilateral_strategy.py` exercises this boundary for
  both coalitions and verifies that no AUFTRAG is submitted.
- `MooseBridgeClient.execute_strategic_activation()` is the sole controlled
  transition from an activation to plan approval and execution. Immediately
  before submission it checks mission generation, relationship state,
  registered Objective/Goal/Plan identity, objective state, duplicate
  execution history, and current phase feasibility. It then delegates to the
  existing `execute_plan()` and `MissionExecutionService` COMMANDER path.
- A failure before an execution attempt is created restores the Plan to
  validated state. Once an attempt exists, its persisted execution record is
  authoritative and the activation cannot be executed again.
- `examples/sdk/execute_bilateral_strategy.py` activates one selected decision
  for each coalition and executes both concurrently as one bounded live test.
- `BilateralConflictCoordinator` schedules blue and red independently using DCS
  mission time. Recommendation and activation are serialized only while shared
  snapshots and reservations are established; COMMANDER execution remains
  concurrent.
- Per-coalition candidate cooldowns distinguish completed, blocked, and failed
  work. Cooldown candidates are deferred before planning, allowing the next
  eligible objective to be selected without creating duplicate Goals or Plans.
- Blocked and failed plans explicitly fail any still-active strategic Goal, so
  duplicate-open-goal protection cannot deadlock later cycles.
- `strategic_conflict_cycle` audit records retain each decision-cycle outcome.
- `examples/sdk/run_bilateral_conflict.py` is the bounded three-cycle live
  acceptance script with editable cadence and cooldown constants.

Milestone 3 acceptance is complete.

Live acceptance status:

- One bounded bilateral cycle has been verified on Caucasus. Blue and red were
  activated concurrently and each completed a full AUFTRAG lifecycle through
  its coalition COMMANDER. The red STRIKE destroyed its verified bridge and
  completed its plan; the blue BOMBRUNWAY failed to damage its runway and
  correctly left its plan blocked. This validates both successful and failed
  terminal execution paths without treating tactical failure as a coordinator
  error.
- A bounded three-cycle-per-coalition Caucasus run completed successfully. Both
  coalitions submitted full AUFTRAG lifecycles through their COMMANDERs while
  executions overlapped. Red completed one verified bridge strike and then
  attempted a verified port; blue attempted runway denial against Sochi-Adler
  and Nalchik. Completed and blocked candidates received cooldowns, later cycles
  selected alternatives while those cooldowns were active, and repeated targets
  were admitted only after their cooldown elapsed. No duplicate open strategic
  requirement remained.
- The same live run exercised mixed terminal outcomes: completed, tactically
  failed, weighted-damage shortfall, and mission-success-with-strategic-shortfall.
  These remained coalition-local and did not stop the opposing controller.
- Recurring coordination remains covered by deterministic SDK tests, including
  next-candidate selection during cooldown, terminalization after blocking, and
  overlapping blue/red execution.

Acceptance test:

- Run both controllers autonomously for at least three decision cycles.
- Blue and red each submit and complete or fail at least one AUFTRAG lifecycle.
- All commands, assignments, outcomes, and strategic assessments are audited.
- No coalition overbooks its own COHORT capacity and no duplicate AUFTRAG is
  created for the same open requirement.

This milestone is the first playable automated-war release.

## Milestone 4: Hold, defend, and react

**Outcome:** Capturing or damaging an objective changes later behavior instead
of ending at the first successful AUFTRAG.

**Status:** Completed and accepted against the live Caucasus mission.
The first bounded acceptance test used `PATROLZONE` to let red claim neutral
`OPSZONE:Town Gali`, then blue took the opposing zone with `CAPTUREZONE` using
two combat groups. Completion was confirmed from the changed OPSZONE owner
rather than AUFTRAG success alone. A required persistent blue `PATROLZONE`
reported `Executing` while optional logistics was submitted, and the red rule
engine selected CAPTURE of the same objective as its response. Subsequent map
inspection showed that only the ammunition truck remained in the zone with
zero combat power. `Executing` was therefore an insufficient security
postcondition. Execution now restricts MOOSE recruitment to the exact
Python-qualified COHORT pool and requires an assigned, alive ground guard
inside the zone whose own MOOSE threat level is positive before consolidation
completes. A logistics vehicle cannot satisfy this condition. The live rerun
passed with an assigned combat-capable blue guard, positive in-zone threat, and
a coherent red recapture selection. A later live run with dynamic force sizing
reached the same captured and guarded state, then found that red had only six
ground assets for an eight-unit counterattack after its initial occupation force
was lost. This is a valid recapture intent but not a currently executable plan;
the decision is therefore deferred with the concrete shortfall rather than
rejected as a policy-invalid target. The final live rerun passed with this
resource-deferred response (`8` ground units required, `6` available).
Both coalition readiness reports exposed an available RECON-capable COHORT, so the prior
lost-contact reacquisition shortfall no longer blocked the reaction. The
inverse blue-to-red capture sequence has also passed live. Neutral OPSZONEs are
claimed by `PATROLZONE` or `ONGUARD`; `CAPTUREZONE` is reserved for taking an
opposing coalition's zone. Capture assault groups receive a ten-minute
transition hold while persistent security is established. Verified SCENERY
damage was separately accepted live: destroying strategic bridge and port
components updated objective health, aggregate strategic loss reports, and
subsequent strategic state.

The production CAPTURE planner now applies that ownership distinction itself.
For neutral objectives its persistent claim patrol is the guard; for opposing
objectives it separates the bounded `CAPTUREZONE` assault from persistent
security. Ground packages are sized from objective value, existing friendly
combat strength, and fresh or degraded coalition-private ground INTEL. The
same sizing model reinforces DEFEND plans only by their calculated shortfall,
with a hard eight-unit planning cap. The live acceptance script exercises the
production neutral-claim path before the opposing recapture decision. It
accepts either an immediately selected feasible response or a resource-deferred
response whose plan and shortfall remain available for later reconsideration.

Required work:

1. Confirm CAPTURE from objective ownership, not only from MOOSE mission
   success.
2. After capture, keep useful logistics in the area and assign combat forces to
   persistent ONGUARD and/or PATROLZONE defense according to threat and value.
3. Feed verified SCENERY baseline health and destruction events into objective
   health before and after attacks.
4. Reassess active goals after ownership changes, strategic damage, relevant
   INTEL changes, or meaningful force losses.
5. Replan or reinforce when the strategic condition remains unmet; do not abort
   otherwise valid running missions merely because information changes.

Acceptance test:

- One coalition captures a defended OPSZONE and establishes a combat-capable
  guard rather than leaving only a supply vehicle.
- The opponent subsequently selects a feasible recapture or attack goal, or
  records a deferred recapture decision with a concrete current asset shortfall.
- Destroying a verified bridge or infrastructure component updates objective
  health, its aggregate strategic loss report, and future goal selection.

Implementation entry points:

- The rule-based CAPTURE planner claims neutral OPSZONEs with a persistent
  combat `PATROLZONE`. It reserves `CAPTUREZONE` for opposing ownership and
  follows that assault with a separately sized persistent security patrol.
- CAPTURE and DEFEND ground requirements use auditable, bounded force sizing
  from objective value, friendly combat presence, and coalition-private enemy
  INTEL; zero-threat logistics presence does not satisfy combat security.
- Plan execution confirms CAPTURE from refreshed OPSZONE ownership and leaves
  the established patrol in `running` state instead of waiting for it to end.
- `examples/sdk/test_capture_reaction.py` is the bounded live acceptance script
  for capture, ownership confirmation, persistent security, and the opponent's
  immediate or resource-deferred recapture decision.
- `tests/test_operational.py` covers the complete deterministic transition from
  capture through guard establishment to changed opponent goal derivation.

## Milestone 5: Stable mission-length conflict

**Outcome:** The conflict loop survives normal runtime failures and can run for
an entire DCS mission without accumulating contradictory state.

**Status:** In progress. The coordinator now has one canonical mission-bound
runner, configurable manual or automatic war declaration, compact cycle/run
status, and an explicit stop at the current mission-generation boundary. The
older single-coalition controller path has been removed.

An interrupted SDK client is now recovered before either coalition may select
new work. The coordinator restores current audit-session cycle numbers and
cooldowns, reconciles executing coordinator plans against live MOOSE AUFTRAG
snapshots, and reattaches to recognized running AUFTRAGs without submitting
duplicates. A successfully recovered phase with remaining work receives fresh
feasibility validation and explicit coordinator approval before a new attempt
continues those phases. A plan interrupted before its first AUFTRAG submission
uses the same safe revalidation boundary. Ambiguous submitted mission state
aborts the runner instead of risking duplicate tasking. Concurrent coordinator
instances remain forbidden. Recovered persistent capture guards must also pass
the normal ownership and combat-presence confirmation before their phase can
complete.

The first extended Caucasus soak exceeded 80,000 seconds of accelerated DCS
mission time. The coordinator remained live, an idle same-mission SDK-client
restart restored cycle numbers and cooldowns, and mission end stopped both
workers without following the next generation. The run exposed two load and
transport issues. Control API event-wait timeouts now retain their structured
timeout type, so the normal ten-second RECON position-sampling tick no longer
blocks every RECON plan. Repeated cycles with no eligible candidate now use a
configurable mission-time backoff, which is also restored after a same-session
client restart.

A live same-mission SDK-client restart on Caucasus confirmed both recovery
boundaries: the coordinator reattached to the existing red `AUFTRAG:6` without
submitting it again, while a blue plan interrupted before submission was
revalidated and created its first mission as `AUFTRAG:7`. The run then exposed
that the reattached persistent neutral-claim patrol completed its phase at
`Executing` before normal ownership and combat-presence confirmation. Recovery
now applies that confirmation too; automated regression coverage and the
focused live retest described below both pass.

Live mission-bound acceptance has passed on Caucasus, including a clean rerun
after correcting duplicate mission-boundary handling. Both coalition workers
stopped at the same mission boundary while active AUFTRAGs were being monitored,
neither worker followed the next generation, and daemon generation `0 -> 1`
reset every mission-scoped snapshot category to zero. Both interrupted attempts
retained generation `0` and the original audit session, while generation `1`
contained zero restorable execution attempts. Execution audit snapshots now
retain the generation and audit session in which their attempt began.

A further Caucasus live run on 2026-09-10 recovered blue's existing
`CAPTUREZONE` (`AUFTRAG:15`), revalidated the remaining consolidation phase,
and established a new patrol with six assigned combat-capable units inside
the uncontested blue OPSZONE. Red also recovered an interrupted DEFEND phase
containing only skipped optional missions; a later blue DEFEND goal completed
at its deadline. Idle decision intervals remained above the configured
300 mission seconds. No RECON was submitted, and the restart did not interrupt
a neutral claim patrol, so that run did not exercise those focused cases.
The final mission end interrupted a decision refresh and escaped as
`Example failed: DCS mission ended`. The Control API now preserves
`DcsMissionEndedError`, and the coordinator treats mission end during readiness
or recommendation as a terminal boundary for both workers, even before the
passive watcher updates local generation. Cleared next-generation readiness is
checked after the boundary check. Automated regressions cover this path and
preserve unrelated decision errors; its live retest remains open.

The subsequent focused `recon_intel_test.py` live run passed on Caucasus.
Blue `AUFTRAG:2` completed its RECON lifecycle with MOOSE success, ten spatial
samples, 100% potential area coverage, sufficient sampling, a satisfied
requirement, and complete history. The assigned MQ-9 contributed one new
contact (`GROUP:Red Camp Achigava Refueler-1`), with a first-detection delay of
1,045 mission seconds. The former ten-second control event-wait failure did
not abort this execution, providing live acceptance of the shared RECON
sampling path. The neutral-claim recovery acceptance is documented below;
the precise decision-refresh mission-end race remains an automated check.

The subsequent mission-end live retest also passed: blue `AUFTRAG:2`
(`BOMBRUNWAY`) and red `AUFTRAG:3` (`STRIKE`) were interrupted after reaching
`Started`. Both execution attempts recorded the mission-end reason, both
workers emitted `mission_changed`, and the generation-0 runner printed its
summary and `PASS` without following another mission. The two cooldowns in
that summary belong to the terminating coordinator instance; this output alone
does not verify the next mission's persisted state. This live run confirms
shutdown during active execution. The narrower race during a readiness or
recommendation refresh remains covered by deterministic regressions rather
than this live timing.

`examples/sdk/prepare_claim_recovery.py` now prepares that case directly:
it selects a feasible neutral OPSZONE for red through the production
recommendation and activation path, interrupts its client immediately after
PATROLZONE submission, verifies the current-session audit checkpoint, and
checks that the zone is still neutral. The operator then starts the canonical
mission conflict runner to exercise recovery. Automated checks confirm that
the interruption preserves an executing, recoverable plan and submits exactly
one patrol without cancelling it.

The focused neutral-claim live acceptance passed on Caucasus in mission
generation 1. Preparation submitted red `AUFTRAG:2` for neutral
`OPSZONE:Town Gali` and verified its persisted checkpoint. The normal runner
reattached to that same patrol without another submission. Its recovered
claim completed only after `strategic.security_established` reported
`owner=red`, `contested=False`, `threat_red=16`, and four assigned ground
combat units inside the zone. Remaining consolidation work was revalidated;
unavailable optional air defense and logistics were skipped, then the plan
reported `plan.recovered status=completed`.

The same run continued beyond 23,900 mission seconds. Red completed two
infrastructure destruction plans and five DEFEND plans. Blue's repeated BAI
and BOMBRUNWAY attempts returned unsuccessful MOOSE outcomes; the runner
continued to handle them without stopping red. Their tactical causes are not
established by the console output. Mission end interrupted a red DEFEND goal
and a blue BAI, both workers emitted `mission_changed`, and the final summary
reported `recoveries=1` with one completed recovery and `PASS`. This closes
the focused neutral-claim recovery test, not the remaining Milestone 5 work
on retention, audit growth, command load, and cross-generation state checks.

Semantic audit retention is implemented with a default 16 MiB compaction
target, three mission scopes including the active mission, and up to 256
additional recent history records. Compaction retains the latest execution
snapshot per attempt (including accumulated events and complete restore
context), RECON results, diplomacy, coalition schedules, and candidate
cooldowns. The active mission's recovery data is protected even when it exceeds
the target; the overshoot is logged and exposed through `control.status`.
Atomic file replacement preserves the original audit on failure, and startup
indexing of large existing files is compacted incrementally before the file is
rewritten on open. Retention can be disabled or configured through daemon CLI
options. Raw protocol logging and growth of indispensable current-mission
state remain separate from this bounded history policy.

An offline check on a copy of the 81,295,524-byte live audit reduced it to
6,767,440 bytes and successfully reloaded the compacted records. The original
live file was unchanged. Regression coverage verifies cooldown and idle
schedule recovery, cumulative execution data, scope isolation, bounded generic
history, delayed cycle records, oversized protected checkpoints, failed atomic
replacement, and appending after a partial trailing record.

Live startup with retention enabled on 2026-09-11 confirmed one successful
compaction, approximately 6.9 MB on disk, and no protected-data overshoot.
After a fresh DCS mission in the same daemon session, the runner recovered
red `PLAN:STRATEGIC:red:9ccdbd29ce9193f2` and its existing `AUFTRAG:2`
PATROLZONE without resubmitting it. The claim guard confirmed red ownership,
an uncontested zone, and four assigned combat units inside Town Gali before
reconciliation and `plan.recovered status=completed`. Blue later completed
BAI, opposing CAPTUREZONE, and consolidation with three assigned combat units
inside the now-blue zone. The live audit status at inspection showed
10,677,723 bytes, 599 records, one compaction, and no overshoot. This confirms
startup compaction followed by normal writes and client recovery under the
new policy. A second compaction during active execution was not observed
at that inspection. The final generation-1 run subsequently stopped cleanly:
`recoveries=1` with one completed recovery, blue with 17 cycles and 10 attempts
(three completed, seven blocked), and red with 37 cycles and five attempts
(two completed, three blocked). Both workers reported `mission_changed` and
the runner printed `PASS`. Startup compaction, subsequent client recovery,
continued bilateral operation, and mission-end shutdown are therefore accepted
live under the retention policy; in-flight compaction remains covered by the
automated checks rather than this console evidence.

Closure review, 2026-09-11:

- Client recovery, neutral-claim reconciliation, audit startup compaction, and
  bilateral mission-end shutdown have live acceptance above. Reconnect replay,
  reliable-event deduplication, and the decision-refresh mission-end race have
  automated coverage. These results do not establish recovery of an active
  plan across a daemon restart, which creates a new audit session.
- Event history is bounded, and semantic audit retention protects recovery
  checkpoints. Review found that full readiness was refreshed before checking
  decision cadence or idle backoff. The reactive observation implementation
  described below addresses this in the canonical mission runner; live load
  and reaction acceptance remain pending.
- Cross-generation isolation has automated checks for SDK registries,
  diplomacy, execution history, and coordinator termination. The live
  `test_mission_reset.py` checks world state, objectives, and goals across two
  mission ends; it does not explicitly seed and assert every plan, reservation,
  diplomacy incident, destruction result, and restored scheduling checkpoint.
- Deterministic fixtures and stable ordering already exist. Complete the
  acceptance review with a recorded bilateral decision fixture and explicit
  repeatability assertions; add a seed only if a Python-controlled random
  choice actually requires one.
- Readiness, relationship, cycle, and final run summaries exist. The remaining
  reporting work is one combined current campaign report covering mission
  scope, active plans, recovery, scheduling, and retention status.
- The extended soak records accelerated mission time. Its documented output
  does not establish 60 minutes of wall-clock runtime. Record wall-clock
  duration and restart boundaries in the final acceptance run. Concurrent
  coordinators are prohibited operationally; automatic enforcement is also
  worth addressing after the observed duplicate preparation run.

Reactive observation is implemented as a shared monitor independent of coalition
execution and decision cadence. The canonical runner checks events and time
every two wall-clock seconds and samples six selected snapshot kinds every 15
mission seconds with a wall-clock fallback. Event and sampled situation changes
can interrupt a planning pause; coalition-private contact data only wakes its
observer. Reactive decisions are coalesced with five-second wall-clock spacing,
and always refresh full readiness and retain normal candidate cooldowns and
capacity checks. Busy coalitions process pending changes after their current
plan finishes. A restarted monitor requests one assessment after recovery to
cover changes during downtime. Cycle audit/output records its trigger and the
runner reports observation and decision-refresh counters.

Automated checks cover reduced idle readiness/snapshot requests, private contact
events, sampled attacks and asset availability, contact movement, event history
gaps, paused and accelerated mission clocks, restored cooldowns, event bursts,
observation during active execution, failure cleanup, and mission end while idle.
The complete `python -m pytest tests -q` run passed with 1,132 tests and three
skips after this implementation.
A short live run must still confirm reduced snapshot traffic and timely reaction;
the procedure is in `examples/sdk/README.md`. Next, extend the two-generation
reset acceptance to all mission-scoped controller state, consolidate campaign
reporting, and perform the final measured soak. Milestone 5 remains in progress.

The canonical runner now automatically writes rotating JSONL diagnostics to
`logs/conflict.jsonl` with run identity, UTC/wall/mission time, audit scope,
decision candidates and reasons before submission, observed event/object changes,
execution callbacks, cycle outcomes, counters, standard Python logs, and explicit
completion/interruption/failure records. Diagnostic retention is approximately
8 MiB per file with five backups and does not replace recovery audit checkpoints.
`examples/sdk/report_conflict.py` provides a read-only summary of the latest or
specified retained run plus a bounded supplemental DCS log excerpt. It reports
missing startup history and tolerates incomplete records. This supplies a shared
test-diagnostic report; the broader current campaign report and live acceptance
remain open.

The live run `b64706b925984246a2dcc21785af18ce` confirmed diagnostic collection,
one completed red bridge strike, retained cooldowns, and clean bilateral shutdown.
It exposed a 23.557-second startup observation gap while initial decisions held
the shared planning lock; see `CONFLICT_RUN_2026-09-11_074308.md`. There were no
idle cycles, so this run did not validate interruption of idle backoff.

The observation lock coupling is now corrected: lightweight event/clock polling
does not acquire the planning lock, while a separate snapshot sampler retains
that boundary. Control-backed clock reads use daemon status without sending a
DCS command or applying world snapshots to the SDK. The clock reflects observed
traffic/heartbeats, not extrapolated time. Mission-end signals cancel pending
planning steps; late changes during readiness remain queued. Diagnostics now
separate snapshot-boundary lock wait from event-poll duration. Deterministic
regressions suspend readiness, recommendation, and activation indefinitely and
verify continued polling, mission-end shutdown, task cleanup, and no subsequent
execution; another suspends sampling and verifies continued event polling.
Live confirmation of the corrected startup behavior remains pending.

The subsequent live run `126b1bd6120147c897df431991499d22` closes that startup
observation-lock check: 124 event observations had a maximum interval of 2.020
seconds and maximum call duration of 0.008 seconds, while snapshot-boundary wait
reached 18.031 seconds independently. Both workers stopped at mission end. Red
completed bridge destruction, maritime-site destruction, and capture with guarded
consolidation of Town Gali. A separate issue remains: SDK mission time regressed
from 4,921.140 to 3,804.536 around red's first maritime damage assessment, yielding
a cooldown deadline already in the past at the next decision. Follow-up traced
the old time to a retained blue F-16 destruction event replayed before red's
assessment. State now rejects duplicate events before clock processing and
preserves the scheduling clock and unrelated evidence when applying older or
untimed events. Regression tests reproduce the original timestamps and verify
that the corrected cooldown excludes the candidate at the next decision; live
confirmation remains pending. The one idle
cycle resumed after its normal deadline, so early backoff interruption remains
unproven. See `CONFLICT_RUN_2026-09-11_075906.md` for the evidence and DCS findings.

Required work:

1. Exercise reconnects, daemon/client restarts, delayed and reordered events,
   and interrupted AUFTRAG reconciliation.
2. Verify that mission end clears all mission-scoped goals, plans, reservations,
   diplomacy, destruction state, and controller scheduling state.
3. Bound event retention, audit growth, decision frequency, and DCS command
   load.
4. Add deterministic scenario seeds or fixtures where Python controls a choice;
   retain normal DCS combat variability as an observed outcome.
5. Provide one concise campaign status report for operators and tests.

Acceptance test:

- Run a 60-minute two-sided conflict soak test with at least one map-server or
  SDK-client restart.
- End the DCS mission and verify that the mission-bound runner terminates. Start
  a fresh runner for each of two restarted missions; no process automatically
  follows a new mission generation.
- No stale goal, reservation, loss, diplomacy incident, or execution attempt
  leaks into the new mission generation.

## Milestone 6: LLM commander on the same rails

**Outcome:** An LLM may prioritize and explain strategic choices without being
able to bypass deterministic safety and execution policy.

Required work:

1. Define a provider-neutral decision request containing the coalition-private
   picture, admissible candidates, doctrine, relationship, constraints, and
   uncertainty.
2. Require a typed response that selects or defers existing candidates and
   provides rationale; the LLM does not invent raw commands or object IDs.
3. Re-run all deterministic policy, feasibility, capacity, and target checks
   after the LLM response.
4. Support `observe`, `recommend`, `approval_required`, and `autonomous` modes
   through the same approval and audit path as the rule engine.
5. Fall back to the deterministic rule engine on timeout, malformed output, or
   rejected choices.

Acceptance test:

- Feed the same recorded tactical picture to the rule engine and an LLM
  adapter.
- Both produce auditable portfolios using only admitted candidates.
- An intentionally invalid LLM choice is rejected before AUFTRAG submission.
- Switching decision sources requires no change to planning or execution code.

## Scope discipline

The following work is deliberately outside the first playable conflict release
unless a milestone acceptance test proves it necessary:

- new strategic goal families beyond CAPTURE, DEFEND, and DESTROY
- a detailed economy or production simulation
- complete logistics and fuel consumption
- perfect historical topography or verification of every infrastructure site
- satellite INTEL
- remote authentication and multi-user administration
- additional infrastructure categories

These remain valid backlog items, but they must not delay Milestones 1-3.
