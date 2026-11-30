# SDK Example Catalog

These examples exercise the public Python SDK against the MoosePyBridge daemon
and a live DCS/MOOSE mission. Unless noted otherwise, start `run_server.ps1`,
start the DCS mission, and edit the constants near the top of the selected
script before running it.

`run_navigation_menu.py` is persistent: run it once, even before the daemon or
mission. It reads `config/navigation.json` plus local overrides, waits for
readiness and recovers across mission changes. See the
[navigation workflow](../../docs/navigation/WORKFLOW.md).

```powershell
python examples/sdk/monitor_global_picture.py
```

## Safety Classes

For installed terrain navaids, use the separate offline example
[`../navigation/import_dcs_beacons.py`](../navigation/import_dcs_beacons.py).
It needs neither the daemon nor a DCS mission and writes only local cache/report
files. See [the navaid importer guide](../../docs/navigation/NAVAIDS.md).

| Class | Meaning |
|---|---|
| Read-only | Refreshes snapshots or reads retained events without changing DCS. |
| Overlay | Temporarily draws and removes F10 map diagnostics. |
| Mission-changing | Creates AUFTRAGs, changes ownership, or changes diplomacy. |
| Destructive | Deliberately damages or destroys a DCS object. |
| Offline/build | Generates or inspects local datasets; DCS may be optional. |

Stop periodic monitors with `Ctrl+C`. Examples use English output and the
default control endpoint `127.0.0.1:42001`.

## Start Here

| Example | Class | Purpose |
|---|---|---|
| `release_smoke_test.py` | Overlay | Validate the SDK, bridge, snapshots, map datasets, and one temporary F10 markup. |
| `check_conflict_readiness.py` | Read-only DCS | Validate the active theater, strategic scope, both coalition force structures, INTEL, capabilities, and admitted objectives before starting conflict control. |
| `recommend_bilateral_strategy.py` | Read-only DCS | Rank feasible blue and red strategic candidates, explain all decisions, and retain an audit without creating Goals, Plans, or AUFTRAGs. |
| `activate_bilateral_strategy.py` | DCS runtime state | Revalidate and atomically activate one selected decision per coalition as a Goal and validated Plan without creating AUFTRAGs. |
| `execute_bilateral_strategy.py` | DCS runtime state | Activate one bounded decision per coalition, then approve and execute both plans concurrently through their MOOSE COMMANDERs. |
| `run_bilateral_conflict.py` | Mission-changing | Run a finite recurring blue/red conflict with independent cadence, concurrent COMMANDER execution, cooldowns, and cycle audit. |
| `run_mission_conflict.py` | Mission-changing | Run both strategic coalition workers until the current DCS mission ends, with manual or automatic war declaration, idle-decision backoff, and same-mission client-restart recovery. |
| `report_conflict.py` | Read-only | Summarize the latest retained conflict diagnostic run and a bounded DCS log excerpt without connecting to the daemon. |
| `prepare_claim_recovery.py` | Mission-changing | Select one feasible neutral OPSZONE for red, declare war if needed, and interrupt the client after a durably recorded PATROLZONE submission; immediately continue with the normal mission conflict runner. |
| `monitor_global_picture.py` | Read-only | Print and validate the complete global picture periodically. |
| `run_auftrag_lifecycle.py` | Mission-changing | Run the representative bounded ONGUARD lifecycle used by the release test. |
| `test_mission_reset.py` | Mission-changing | Verify mission-end/restart generations and mission-scoped state cleanup. |

`auftrag.py` remains as a compatibility entry point for
`run_auftrag_lifecycle.py`.

`example_support.py` provides shared repository bootstrap, daemon connection,
and error handling for executable examples. It contains no mission-specific
configuration and is not intended to be run directly.

### Reactive planning acceptance

With one active mission and no other conflict runner, declare war using the
normal manual setup, then run:

```powershell
python -u examples/sdk/run_mission_conflict.py
```

Start at normal DCS speed. During an idle period, unchanged state should retain
the planning backoff. A new own-INTEL contact, a zone ownership change, or an
attack detected in an owned OPSZONE should produce a cycle with a corresponding
`trigger` before the ordinary retry deadline, subject to the five-second
reaction spacing and active-plan capacity. A cycle can still select nothing
when candidates are infeasible or in cooldown. There is no preemption of an
executing plan. A brief DCS pause must not advance mission-time deadlines;
observation still samples on its wall-clock fallback. Resume, then end the
mission and retain the `Situation observation` counters and the final `PASS`.

The counters separate frequent lightweight polls from periodic batches of six
selected snapshots and full coordinator decision refreshes. They exclude
preflight, execution, and recovery requests, and are not total traffic counters.
Inspect protocol logs if precise command volume or latency is required. The
editable settings are `COORDINATOR_POLL_SECONDS`, `SITUATION_SNAPSHOT_SECONDS`,
and `REACTION_MIN_INTERVAL_SECONDS`.

For the observation-lock regression, retain the startup interval containing
both initial decisions. `observation.polled` should continue while planning is
awaiting responses. Additional snapshot batches can wait at a planning boundary;
`observation.sample_boundary` records that wait separately. End the mission
during planning if convenient: both workers must stop without executing a late
planning result. Clock reads use the daemon's last DCS time, including heartbeats,
and do not advance it during a pause.

The runner automatically retains the important diagnostic data in
`logs/conflict.jsonl` and up to five rotated backups. `Tee-Object` is optional.
After the test, or while it runs, read the latest retained run with:

```powershell
python examples/sdk/report_conflict.py
```

The report reads local files only and includes a bounded excerpt from the newest
standard DCS profile log. `--dcs-log` overrides that choice. DCS excerpt lines
are not automatically matched to the run's time range. The JSONL records include
`run_id`, UTC and mission time, decision reasons, changed objects, AUFTRAG events,
and errors. Normal shutdown, Ctrl+C, and handled failures are recorded; a forced
process termination may leave only the last flushed record. Diagnostic history
rotates at approximately 8 MiB per file, with five backups, and is separate from
the recovery audit. Use `--diagnostics-log` on the runner and the matching `--log`
on the report for a custom path.

### Neutral claim recovery acceptance

Start a fresh Caucasus test mission and the daemon, with no other conflict
runner active. Keep DCS at normal speed. Run these commands in PowerShell:

```powershell
python -u examples/sdk/prepare_claim_recovery.py 2>&1 | Tee-Object -FilePath claim-preparation.log
if ($LASTEXITCODE -eq 0) {
    python -u examples/sdk/run_mission_conflict.py 2>&1 | Tee-Object -FilePath claim-recovery.log
}
```

The preparation script declares war for red if necessary. It limits its
recommendation to verified neutral, uncontested OPSZONEs and uses the normal
planner, activation, COMMANDER, and execution audit path. Immediately after
the PATROLZONE submission it deliberately interrupts its client and confirms
the persisted execution checkpoint and the still-neutral owner. It prints
`CHECKPOINT READY` and exits successfully; this is preparation, not a passed
recovery test. DCS and the daemon must stay running between the two clients.
Do not rerun preparation once a claim has been submitted. An unsuccessful
preparation reports its reason and prevents automatic runner startup.

The normal runner must report `plan.recovery_started` with the same AUFTRAG id
without resubmitting the claim. While the zone remains neutral, `Executing`
alone must not complete that claim phase. Completion requires the normal
`strategic.security_established` ownership and assigned combat-presence check,
followed by phase reconciliation and eventual `plan.recovered`. Later optional
support phases may be revalidated and submitted as legitimate new work.
If ownership changed before recovery began, that run does not exercise the
still-neutral guard case. The normal runner continues bilateral conflict after
recovery; stop it with Ctrl+C when the required output has been collected.

## Monitoring

| Example | Class | Purpose |
|---|---|---|
| `monitor_commanders.py` | Read-only | Print COMMANDER, LEGION, asset, and mission status. |
| `monitor_legion.py` | Read-only | Print one LEGION or all LEGION objects periodically. |
| `monitor_intel.py` | Read-only | Print INTEL agents, contacts, and clusters. |
| `monitor_group_distance.py` | Read-only | Track the distance between configured groups. |
| `monitor_relationship.py` | Read-only | Print diplomacy state, escalation, incidents, and doctrine. |
| `monitor_player_aircraft.py` | Overlay | Draw the FLIGHTGROUP ME route and monitor player-to-waypoint distance, true bearing, and cross-track error; stop polling and remove the line on leave/exit. |
| `monitor_player_menu.py` | In-game menu | Enable two MOOSE group-radio test actions: a cockpit message and a click event printed in Python. Remove menus on last occupant leave or Ctrl+C. |
| `run_navigation_menu.py` | In-game menu / Overlay / SRS | Show/hide the ME route, request navigation or Flight status, enable/disable hints, browse Navaids or Airfields / ATC, and run Hound/MSRS Copilot tone, TTS and sender-queue checks through the general radio arbiter. Flight status includes optional FLIGHTGROUP FSM, altitude/weather, IAS/TAS/GS/Mach, and MAG/TRUE directions in a grouped 15-second readout. Lists initialize once per new group menu; Refresh nearby updates ordering later. Airfield radio data is joined to live MOOSE AIRBASE objects by numeric ID and never tunes the cockpit. Navaids and Airfields / ATC require the local importer cache but no FLIGHTGROUP. Replaces the test menu for this run. |
| `monitor_airbase_capture.py` | Read-only | Observe airbase ownership and objective transitions. |
| `monitor_unit_lost.py` | Destructive | Trigger an explosion and verify the resulting destruction event and snapshots. |
| `territories.py` | Read-only by default | Inspect passive TERRITORY objects; optional owner changes are disabled by default. |

## Missions And Planning

| Example | Class | Purpose |
|---|---|---|
| `recon_intel_test.py` | Mission-changing | Assign RECON and assess detections attributed to its assets. |
| `test_arty_weapon_selection.py` | Mission-changing | Validate artillery ranges, weapon flags, synchronization, and execution. |
| `select_arty_cohort.py` | Mission-changing | Rank fire-support candidates and execute the selected option. |
| `plan_capture_goal.py` | Mission-changing | Build, approve, and execute a CAPTURE strategic plan. |
| `plan_defend_goal.py` | Mission-changing | Build, approve, and execute a DEFEND strategic plan. |
| `plan_destroy_goal.py` | Mission-changing | Execute DESTROY strike rounds until weighted damage is sufficient. |
| `attack_strategic_objective.py` | Destructive | Plan and optionally execute a verified SCENERY infrastructure attack. |
| `plan_deny_runway_goal.py` | Mission-changing | Plan and execute runway denial. |
| `generate_strategic_objectives.py` | Read-only DCS | Generate and inspect scoped objectives from territories and normalized infrastructure. |

## Diplomacy And Events

| Example | Class | Purpose |
|---|---|---|
| `declare_war.py` | Mission-changing | Explicitly transition the coalition relationship to war. |
| `test_border_violation.py` | Mission-changing | Validate tolerance timing, deduplication, and incursion escalation. |
| `test_opszone_relationship.py` | Mission-changing | Validate future OPSZONE capture events and diplomacy scoring. |
| `test_capture_reaction.py` | Mission-changing | Capture one configured OPSZONE, confirm its persistent combat patrol, and validate that the opponent selects a feasible recapture or defers it with a concrete asset shortfall. |

## Topography And Routing

| Example | Class | Purpose |
|---|---|---|
| `capture_topography_coverage.py` | Offline/build | Export mission-defined all/low/high topography coverage areas. |
| `verify_topography_overlay.py` | Overlay | Draw a bounded sample of normalized topography in DCS F10. |
| `verify_road_alignment.py` | Overlay | Compare OSM road samples with native DCS roads. |
| `verify_surface_alignment.py` | Overlay | Compare normalized land/water samples with DCS surface types. |
| `draw_coastline_overlay.py` | Overlay | Draw the normalized coastline in DCS F10. |
| `inspect_ground_route.py` | Overlay | Compare strategic Python routing with a native DCS road route. |
| `benchmark_road_routing.py` | Read-only | Benchmark Python A* and native DCS path calculation. |

## Infrastructure

| Example | Class | Purpose |
|---|---|---|
| `verify_scenery_representation.py` | Overlay/build | Verify any normalized infrastructure, railway, settlement, bridge, or junction feature against fixed DCS scenery. |
| `monitor_scenery_verification_markers.py` | Overlay/build | Continuously turn live F10 `verify OBJECT_ID` markers into reviewed scenery surveys. |
| `test_scenery_damage.py` | Destructive | Explode any confirmed fixed scenery target and assess its generic feature baseline. |

## Inspection

| Example | Class | Purpose |
|---|---|---|
| `inspect_ammunition.py` | Read-only | Print classified ammunition for configured groups. |

## Conventions

- Configuration belongs in named constants near the top of each script.
- Object IDs, zones, LEGIONs, and COMMANDERs must match the active mission.
- Read-only examples do not create AUFTRAGs or persist strategic state.
- Overlay examples remove their own F10 markups before exiting.
- Destructive examples require an explicit armed switch or a verified target.
- Compatibility entry points contain no independent workflow logic.
