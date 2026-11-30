from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from moosebridge import (
    AssetRequirement,
    AssetRole,
    BilateralConflictCoordinator,
    BilateralConflictRun,
    BilateralStrategicRecommendation,
    MissionIntent,
    ObjectiveKind,
    OperationalPlan,
    OperationalPlanAssessment,
    OperationalPlanExecution,
    OperationalPlanReconciliation,
    OperationalPlanStatus,
    OwnershipPolicy,
    PlanPhase,
    RelationshipState,
    StrategicAttemptStatus,
    StrategicCoalitionCycle,
    StrategicCoordinatorConfig,
    StrategicRecoveryStatus,
    StrategicCycleStatus,
    StrategicDecision,
    StrategicDecisionDisposition,
    StrategicDecisionPortfolio,
    StrategicDecisionReasonCode,
    StrategicDecisionActivation,
    StrategicGoal,
    StrategicGoalAction,
    StrategicGoalStatus,
    StrategicObjective,
    PlanReconciliationStatus,
    format_bilateral_conflict_run,
    format_strategic_coalition_cycle,
)
from moosebridge.clock import DcsTime
from moosebridge.server import DcsMissionEndedError
from moosebridge.state import MooseBridgeState
from moosebridge.strategic_observation import ConflictObservation, ConflictSituationMonitor


class _Readiness:
    def __init__(self, client: _Client) -> None:
        self._client = client

    @property
    def mission_generation(self) -> int:
        return self._client.state.mission_generation

    @property
    def mission_time(self) -> float | None:
        return self._client.state.clock.mission_time

    def require_ready(self) -> _Readiness:
        return self


class _AuditServer:
    def __init__(self) -> None:
        self.records: list[tuple[str, dict[str, object]]] = []
        self.query_records: list[dict[str, object]] = []

    async def append_audit_record(
        self,
        record_type: str,
        payload: dict[str, object],
    ) -> dict[str, object]:
        self.records.append((record_type, payload))
        return payload

    async def query_audit_records(
        self,
        *,
        record_type: str | None = None,
        plan_id: str | None = None,
        attempt_id: str | None = None,
        latest_attempts: bool = False,
    ) -> tuple[dict[str, object], ...]:
        del latest_attempts
        result = []
        for record in self.query_records:
            payload = record.get("payload")
            if record_type is not None and record.get("record_type") != record_type:
                continue
            if plan_id is not None and isinstance(payload, dict) and payload.get("plan_id") != plan_id:
                continue
            if attempt_id is not None and isinstance(payload, dict) and payload.get("attempt_id") != attempt_id:
                continue
            result.append(record)
        return tuple(result)


class _Client:
    def __init__(
        self,
        recommendation: BilateralStrategicRecommendation,
        activations: dict[str, StrategicDecisionActivation],
    ) -> None:
        self.state = SimpleNamespace(
            mission_generation=0,
            clock=DcsTime(mission_time=100.0),
            audit_session_id="test-session",
        )
        self.relationship = SimpleNamespace(state=RelationshipState.WAR)
        self.server = _AuditServer()
        self.recommendation = recommendation
        self.activations = activations
        self.goals = {
            activation.goal.goal_id: activation.goal for activation in activations.values()
        }
        self.plans = {
            activation.plan.plan_id: activation.plan for activation in activations.values()
        }
        self.excluded_calls: list[dict[str, set[str]]] = []
        self.execute_probe = None
        self.activation_calls: list[str] = []
        self.restore_calls: list[str] = []
        self.monitor_calls: list[str] = []
        self.resume_execute_calls: list[str] = []
        self.recovery_context = None
        self.reconciliation_status = PlanReconciliationStatus.COMPLETED

    async def recommend_bilateral_strategy(self, readiness, **kwargs):
        excluded = {
            coalition: set(candidate_ids)
            for coalition, candidate_ids in kwargs.get("excluded_candidate_ids", {}).items()
        }
        self.excluded_calls.append(excluded)
        portfolios = []
        for portfolio in self.recommendation.portfolios:
            decisions = tuple(
                replace(
                    decision,
                    disposition=StrategicDecisionDisposition.DEFERRED,
                    reason_code=StrategicDecisionReasonCode.COOLDOWN,
                    reason="candidate is in a coordinator cooldown period",
                    goal=None,
                    plan=None,
                    assessment=None,
                )
                if decision.candidate_id in excluded.get(portfolio.coalition, set())
                else decision
                for decision in portfolio.decisions
            )
            portfolios.append(replace(portfolio, decisions=decisions))
        return replace(
            self.recommendation,
            mission_time=readiness.mission_time,
            portfolios=tuple(portfolios),
        )

    async def activate_strategic_decision(self, recommendation, decision, **kwargs):
        self.activation_calls.append(decision.candidate_id)
        return self.activations[decision.candidate_id]

    async def execute_strategic_activation(self, activation, **kwargs):
        if self.execute_probe is not None:
            await self.execute_probe(activation.coalition)
        execution = OperationalPlanExecution(
            plan_id=activation.plan.plan_id,
            commander_id=f"COMMANDER:{activation.coalition}",
            attempt_id=f"{activation.plan.plan_id}/ATTEMPT:1",
            status=activation.plan.metadata.get(
                "test_execution_status", OperationalPlanStatus.COMPLETED
            ),
            blocked_reason=activation.plan.metadata.get("test_blocked_reason"),
        )
        return execution

    def strategic_goal(self, goal_id: str) -> StrategicGoal | None:
        return self.goals.get(goal_id)

    def operational_plan(self, plan_id: str) -> OperationalPlan | None:
        return self.plans.get(plan_id)

    async def restore_operational_plan(self, plan_id: str, *, replace: bool = False):
        assert replace is True
        self.restore_calls.append(plan_id)
        if self.recovery_context is None:
            raise KeyError(plan_id)
        return self.recovery_context

    async def monitor_interrupted_operational_plan(self, plan, **kwargs):
        self.monitor_calls.append(plan.plan_id)
        context = self.recovery_context
        assert context is not None
        if self.reconciliation_status is PlanReconciliationStatus.COMPLETED:
            plan.status = OperationalPlanStatus.COMPLETED
            context.goal.status = StrategicGoalStatus.ACHIEVED
        elif self.reconciliation_status is PlanReconciliationStatus.REVALIDATION_REQUIRED:
            plan.status = OperationalPlanStatus.BLOCKED
        return OperationalPlanReconciliation(
            plan.plan_id,
            f"{plan.plan_id}/ATTEMPT:1",
            self.reconciliation_status,
            (),
        )

    def prepare_plan_retry(self, plan):
        plan.status = OperationalPlanStatus.DRAFT
        return plan

    async def refresh_and_validate_operational_plan(self, plan):
        plan.status = OperationalPlanStatus.VALIDATED
        return OperationalPlanAssessment(plan.plan_id, True, (), ())

    def approve_operational_plan(self, plan, **kwargs):
        plan.status = OperationalPlanStatus.APPROVED
        return plan

    async def execute_plan(self, plan, **kwargs):
        self.resume_execute_calls.append(plan.plan_id)
        plan.status = OperationalPlanStatus.COMPLETED
        context = self.recovery_context
        assert context is not None
        context.goal.status = StrategicGoalStatus.ACHIEVED
        return OperationalPlanExecution(
            plan_id=plan.plan_id,
            commander_id="COMMANDER:blue",
            attempt_id=f"{plan.plan_id}/ATTEMPT:2",
            attempt_number=2,
            status=OperationalPlanStatus.COMPLETED,
        )

    def complete_strategic_goal(
        self,
        goal: StrategicGoal,
        *,
        achieved: bool,
        reason: str | None = None,
    ) -> StrategicGoal:
        goal.status = StrategicGoalStatus.ACHIEVED if achieved else StrategicGoalStatus.FAILED
        goal.failure_reason = None if achieved else reason
        return goal


def _decision(coalition: str, suffix: str) -> tuple[StrategicDecision, StrategicDecisionActivation]:
    objective = StrategicObjective(
        objective_id=f"OBJECTIVE:{suffix}",
        name=suffix,
        kind=ObjectiveKind.OPSZONE,
        ownership_policy=OwnershipPolicy.MOOSE_MANAGED,
        owner="red" if coalition == "blue" else "blue",
        control_object_id=f"OPSZONE:{suffix}",
        strategic_value=80.0,
        priority=80.0,
    )
    goal = StrategicGoal(
        goal_id=f"GOAL:{coalition}:{suffix}",
        name=f"Capture {suffix}",
        coalition=coalition,
        action=StrategicGoalAction.CAPTURE,
        objective_id=objective.objective_id,
        status=StrategicGoalStatus.ACTIVE,
    )
    requirement = AssetRequirement(
        requirement_id=f"REQ:{suffix}",
        role=AssetRole.COMBAT,
        mission_types=("CAPTUREZONE",),
    )
    intent = MissionIntent(
        intent_id=f"INTENT:{suffix}",
        name=f"Capture {suffix}",
        auftrag_types=("CAPTUREZONE",),
        asset_requirements=(requirement,),
        target_object_id=objective.control_object_id,
    )
    plan = OperationalPlan(
        plan_id=f"PLAN:{coalition}:{suffix}",
        name=f"Capture {suffix}",
        goal_id=goal.goal_id,
        coalition=coalition,
        phases=(PlanPhase("seize", "Seize", (intent,)),),
        status=OperationalPlanStatus.VALIDATED,
    )
    assessment = OperationalPlanAssessment(plan.plan_id, True, (), ())
    candidate_id = f"CANDIDATE:{coalition}:{suffix}"
    decision = StrategicDecision(
        candidate_id=candidate_id,
        coalition=coalition,
        objective_id=objective.objective_id,
        objective_name=objective.name,
        action=StrategicGoalAction.CAPTURE,
        effect=None,
        disposition=StrategicDecisionDisposition.SELECTED,
        reason_code=StrategicDecisionReasonCode.SELECTED_FEASIBLE,
        reason="selected for coordinator test",
        objective=objective,
        goal=goal,
        plan=plan,
        assessment=assessment,
    )
    activation = StrategicDecisionActivation(
        activation_id=f"ACTIVATION:{coalition}:{suffix}",
        mission_generation=0,
        recommendation_mission_time=100.0,
        activated_mission_time=100.0,
        candidate_id=candidate_id,
        coalition=coalition,
        relationship_state="war",
        objective=objective,
        goal=goal,
        plan=plan,
        assessment=assessment,
    )
    return decision, activation


def _recommendation(
    *pairs: tuple[StrategicDecision, StrategicDecisionActivation],
) -> tuple[BilateralStrategicRecommendation, dict[str, StrategicDecisionActivation]]:
    decisions = {decision.coalition: decision for decision, _ in pairs}
    portfolios = tuple(
        StrategicDecisionPortfolio(
            coalition=coalition,
            mission_time=100.0,
            decisions=(decisions[coalition],),
        )
        for coalition in ("blue", "red")
        if coalition in decisions
    )
    recommendation = BilateralStrategicRecommendation(0, 100.0, "war", portfolios)
    return recommendation, {
        activation.candidate_id: activation for _, activation in pairs
    }


def _interrupted_record(
    decision: StrategicDecision,
    activation: StrategicDecisionActivation,
) -> dict[str, object]:
    return {
        "record_type": "operational_plan.execution",
        "payload": {
            "audit_session_id": "test-session",
            "mission_generation": 0,
            "plan_id": activation.plan.plan_id,
            "attempt_id": f"{activation.plan.plan_id}/ATTEMPT:1",
            "attempt_number": 1,
            "status": "executing",
            "started_mission_time": 90.0,
            "commander_id": "COMMANDER:blue",
            "plan": {
                "coalition": "blue",
                "approved_by": "Bilateral Conflict Coordinator",
                "metadata": {"candidate_id": decision.candidate_id},
            },
            "goal": {"objective_id": decision.objective_id},
            "objective": {"objective_id": decision.objective_id},
            "missions": [{"auftrag_id": "AUFTRAG:13"}],
        },
    }


def test_blocked_cycle_terminalizes_goal_and_suppresses_candidate_until_cooldown() -> None:
    async def scenario() -> None:
        pair = _decision("blue", "Blocked target")
        recommendation, activations = _recommendation(pair)
        activation = pair[1]
        activation.plan.metadata.update(
            test_execution_status=OperationalPlanStatus.BLOCKED,
            test_blocked_reason="insufficient surviving force",
        )
        client = _Client(recommendation, activations)
        readiness = _Readiness(client)
        coordinator = BilateralConflictCoordinator(
            client,
            lambda: asyncio.sleep(0, result=readiness),
            StrategicCoordinatorConfig(
                blue_cadence_s=10.0,
                red_cadence_s=10.0,
                blocked_cooldown_s=300.0,
                retain_audit=True,
            ),
        )

        first = await coordinator.run_cycle("blue")
        assert first is not None
        assert first.status is StrategicCycleStatus.BLOCKED
        assert first.attempts[0].status is StrategicAttemptStatus.BLOCKED
        assert activation.goal.status is StrategicGoalStatus.FAILED
        assert activation.goal.failure_reason == "insufficient surviving force"
        assert activation.plan.status is OperationalPlanStatus.FAILED

        client.state.clock = DcsTime(mission_time=111.0)
        second = await coordinator.run_cycle("blue")
        assert second is not None
        assert second.status is StrategicCycleStatus.NO_SELECTION
        assert client.excluded_calls[-1]["blue"] == {pair[0].candidate_id}
        assert coordinator.cooldowns[0].available_mission_time == 400.0
        assert [record_type for record_type, _ in client.server.records] == [
            "strategic_conflict_cycle",
            "strategic_conflict_cycle",
        ]
        assert client.server.records[0][1]["audit_session_id"] == "test-session"
        assert client.server.records[0][1]["status"] == "blocked"
        assert client.server.records[1][1]["status"] == "no_selection"

    asyncio.run(scenario())


def test_delayed_destruction_keeps_blocked_candidate_cooldown_in_the_future() -> None:
    async def scenario() -> None:
        pair = _decision("red", "Maritime target")
        recommendation, activations = _recommendation(pair)
        pair[1].plan.metadata.update(
            test_execution_status=OperationalPlanStatus.BLOCKED,
            test_blocked_reason="weighted destruction not achieved",
        )
        client = _Client(recommendation, activations)
        client.state = MooseBridgeState(clock=DcsTime(mission_time=1617.730))

        async def execute_probe(coalition):
            client.state.apply_message({"type": "heartbeat", "source": "dcs", "mission_time": 4921.140})
            client.state.apply_message({
                "type": "event", "id": "retained-loss", "event": "object.destroyed",
                "mission_time": 3804.536,
                "payload": {"object_id": "SCENERY:Lost", "object_type": "SCENERY"},
            })

        client.execute_probe = execute_probe
        coordinator = BilateralConflictCoordinator(
            client,
            lambda: asyncio.sleep(0, result=_Readiness(client)),
            StrategicCoordinatorConfig(red_cadence_s=10.0, blocked_cooldown_s=300.0),
        )
        first = await coordinator.run_cycle("red")
        assert first.status is StrategicCycleStatus.BLOCKED
        assert first.completed_mission_time == 4921.140
        assert first.attempts[0].cooldown.available_mission_time == pytest.approx(5221.140)

        client.state.apply_message({"type": "heartbeat", "source": "dcs", "mission_time": 4940.362})
        second = await coordinator.run_cycle("red")
        assert second.status is StrategicCycleStatus.NO_SELECTION
        assert client.excluded_calls[-1]["red"] == {pair[0].candidate_id}
        assert len(client.activation_calls) == 1

    asyncio.run(scenario())


def test_no_selection_uses_mission_time_backoff_before_recommending_again() -> None:
    async def scenario() -> None:
        recommendation = BilateralStrategicRecommendation(
            0,
            100.0,
            "war",
            (
                StrategicDecisionPortfolio("blue", 100.0, ()),
                StrategicDecisionPortfolio("red", 100.0, ()),
            ),
        )
        client = _Client(recommendation, {})
        readiness = _Readiness(client)
        coordinator = BilateralConflictCoordinator(
            client,
            lambda: asyncio.sleep(0, result=readiness),
            StrategicCoordinatorConfig(
                blue_cadence_s=10.0,
                red_cadence_s=10.0,
                no_selection_backoff_s=300.0,
                retain_audit=False,
            ),
        )

        first = await coordinator.run_cycle("blue")
        assert first is not None
        assert first.status is StrategicCycleStatus.NO_SELECTION

        client.state.clock = DcsTime(mission_time=399.0)
        assert await coordinator.run_cycle("blue") is None
        assert len(client.excluded_calls) == 1

        client.state.clock = DcsTime(mission_time=400.0)
        second = await coordinator.run_cycle("blue")
        assert second is not None
        assert second.status is StrategicCycleStatus.NO_SELECTION
        assert second.cycle_number == 2
        assert len(client.excluded_calls) == 2

    asyncio.run(scenario())


def test_coordinator_restores_no_selection_backoff_from_current_session() -> None:
    async def scenario() -> None:
        recommendation = BilateralStrategicRecommendation(
            0,
            100.0,
            "war",
            (
                StrategicDecisionPortfolio("blue", 100.0, ()),
                StrategicDecisionPortfolio("red", 100.0, ()),
            ),
        )
        client = _Client(recommendation, {})
        client.server.query_records.append(
            {
                "record_type": "strategic_conflict_cycle",
                "payload": {
                    "audit_session_id": "test-session",
                    "mission_generation": 0,
                    "coalition": "blue",
                    "cycle_number": 7,
                    "started_mission_time": 95.0,
                    "status": "no_selection",
                    "attempts": [],
                },
            }
        )
        readiness = _Readiness(client)
        coordinator = BilateralConflictCoordinator(
            client,
            lambda: asyncio.sleep(0, result=readiness),
            StrategicCoordinatorConfig(
                blue_cadence_s=1.0,
                red_cadence_s=1.0,
                no_selection_backoff_s=20.0,
                retain_audit=False,
            ),
        )

        await coordinator._load_audit_state()
        assert await coordinator.run_cycle("blue") is None
        assert client.excluded_calls == []

        client.state.clock = DcsTime(mission_time=115.0)
        cycle = await coordinator.run_cycle("blue")
        assert cycle is not None
        assert cycle.cycle_number == 8
        assert cycle.status is StrategicCycleStatus.NO_SELECTION

    asyncio.run(scenario())


def test_coordinator_restores_current_session_cycle_numbers_and_cooldowns() -> None:
    async def scenario() -> None:
        blue = _decision("blue", "Blue audited target")
        red = _decision("red", "Red audited target")
        recommendation, activations = _recommendation(blue, red)
        client = _Client(recommendation, activations)
        for cycle_number, pair in ((3, blue), (7, red)):
            decision = pair[0]
            client.server.query_records.append(
                {
                    "record_type": "strategic_conflict_cycle",
                    "payload": {
                        "audit_session_id": "test-session",
                        "mission_generation": 0,
                        "coalition": decision.coalition,
                        "cycle_number": cycle_number,
                        "started_mission_time": 95.0,
                        "status": "completed",
                        "attempts": [
                            {
                                "candidate_id": decision.candidate_id,
                                "objective_id": decision.objective_id,
                                "status": "completed",
                                "cooldown_until": 500.0,
                            }
                        ],
                    },
                }
            )
        readiness = _Readiness(client)
        coordinator = BilateralConflictCoordinator(
            client,
            lambda: asyncio.sleep(0, result=readiness),
            StrategicCoordinatorConfig(
                blue_cadence_s=1.0,
                red_cadence_s=1.0,
                retain_audit=False,
            ),
        )

        result = await coordinator.run(cycles_per_coalition=1)

        assert result.coalition("blue")[0].cycle_number == 4
        assert result.coalition("red")[0].cycle_number == 8
        assert all(cycle.status is StrategicCycleStatus.NO_SELECTION for cycle in result.cycles)
        assert client.activation_calls == []
        assert client.excluded_calls[0]["blue"] == {blue[0].candidate_id}
        assert client.excluded_calls[1]["red"] == {red[0].candidate_id}

    asyncio.run(scenario())


def test_coordinator_recovers_interrupted_plan_before_selecting_new_work() -> None:
    async def scenario() -> None:
        blue = _decision("blue", "Interrupted target")
        decision, activation = blue
        activation.plan.status = OperationalPlanStatus.EXECUTING
        recommendation = BilateralStrategicRecommendation(
            0,
            100.0,
            "war",
            (
                StrategicDecisionPortfolio("blue", 100.0, (decision,)),
                StrategicDecisionPortfolio("red", 100.0, ()),
            ),
        )
        client = _Client(recommendation, {decision.candidate_id: activation})
        client.recovery_context = SimpleNamespace(
            objective=activation.objective,
            goal=activation.goal,
            plan=activation.plan,
        )
        client.server.query_records.append(_interrupted_record(decision, activation))
        readiness = _Readiness(client)
        coordinator = BilateralConflictCoordinator(
            client,
            lambda: asyncio.sleep(0, result=readiness),
            StrategicCoordinatorConfig(
                blue_cadence_s=1.0,
                red_cadence_s=1.0,
                completed_cooldown_s=300.0,
                retain_audit=False,
            ),
        )

        result = await coordinator.run(cycles_per_coalition=1)

        assert client.restore_calls == [activation.plan.plan_id]
        assert client.monitor_calls == [activation.plan.plan_id]
        assert client.activation_calls == []
        assert result.recoveries[0].status is StrategicRecoveryStatus.COMPLETED
        assert result.recoveries[0].auftrag_ids == ("AUFTRAG:13",)
        assert result.coalition("blue")[0].status is StrategicCycleStatus.NO_SELECTION
        assert client.excluded_calls[0]["blue"] == {decision.candidate_id}

    asyncio.run(scenario())


def test_coordinator_revalidates_remaining_phases_after_recovered_phase() -> None:
    async def scenario() -> None:
        decision, activation = _decision("blue", "Multi-phase target")
        activation.plan.status = OperationalPlanStatus.EXECUTING
        recommendation = BilateralStrategicRecommendation(
            0,
            100.0,
            "war",
            (
                StrategicDecisionPortfolio("blue", 100.0, (decision,)),
                StrategicDecisionPortfolio("red", 100.0, ()),
            ),
        )
        client = _Client(recommendation, {decision.candidate_id: activation})
        client.recovery_context = SimpleNamespace(
            objective=activation.objective,
            goal=activation.goal,
            plan=activation.plan,
        )
        client.reconciliation_status = PlanReconciliationStatus.REVALIDATION_REQUIRED
        client.server.query_records.append(_interrupted_record(decision, activation))
        readiness = _Readiness(client)
        coordinator = BilateralConflictCoordinator(
            client,
            lambda: asyncio.sleep(0, result=readiness),
            StrategicCoordinatorConfig(
                blue_cadence_s=1.0,
                red_cadence_s=1.0,
                retain_audit=False,
            ),
        )

        result = await coordinator.run(cycles_per_coalition=1)

        assert client.restore_calls == [activation.plan.plan_id]
        assert client.monitor_calls == [activation.plan.plan_id]
        assert client.resume_execute_calls == [activation.plan.plan_id]
        assert client.activation_calls == []
        assert result.recoveries[0].status is StrategicRecoveryStatus.COMPLETED
        assert result.recoveries[0].resumed_attempt_id == f"{activation.plan.plan_id}/ATTEMPT:2"

    asyncio.run(scenario())


def test_bilateral_workers_execute_coalitions_concurrently() -> None:
    async def scenario() -> None:
        blue = _decision("blue", "Contested target")
        red = _decision("red", "Contested target")
        recommendation, activations = _recommendation(blue, red)
        client = _Client(recommendation, activations)
        readiness = _Readiness(client)
        started: set[str] = set()
        both_started = asyncio.Event()

        async def probe(coalition: str) -> None:
            started.add(coalition)
            if started == {"blue", "red"}:
                both_started.set()
            await asyncio.wait_for(both_started.wait(), timeout=1.0)

        client.execute_probe = probe
        coordinator = BilateralConflictCoordinator(
            client,
            lambda: asyncio.sleep(0, result=readiness),
            StrategicCoordinatorConfig(
                blue_cadence_s=1.0,
                red_cadence_s=1.0,
                poll_interval_s=0.01,
                retain_audit=False,
            ),
        )

        result = await coordinator.run(cycles_per_coalition=1)

        assert started == {"blue", "red"}
        assert result.coalition("blue")[0].status is StrategicCycleStatus.COMPLETED
        assert result.coalition("red")[0].status is StrategicCycleStatus.COMPLETED

    asyncio.run(scenario())


def test_mission_bound_run_stops_both_workers_without_following_next_generation() -> None:
    async def scenario() -> None:
        blue = _decision("blue", "Blue target")
        red = _decision("red", "Red target")
        recommendation, activations = _recommendation(blue, red)
        client = _Client(recommendation, activations)
        readiness = _Readiness(client)
        started: set[str] = set()
        both_started = asyncio.Event()

        async def probe(coalition: str) -> None:
            started.add(coalition)
            if started == {"blue", "red"}:
                both_started.set()
            await asyncio.wait_for(both_started.wait(), timeout=1.0)

        async def advance_generation(cycle) -> None:
            if cycle.status is StrategicCycleStatus.COMPLETED:
                client.state.mission_generation = 1

        client.execute_probe = probe
        coordinator = BilateralConflictCoordinator(
            client,
            lambda: asyncio.sleep(0, result=readiness),
            StrategicCoordinatorConfig(
                blue_cadence_s=1.0,
                red_cadence_s=1.0,
                poll_interval_s=0.01,
                retain_audit=False,
            ),
        )

        result = await asyncio.wait_for(
            coordinator.run_until_mission_end(on_cycle=advance_generation),
            timeout=1.0,
        )

        assert result.requested_cycles_per_coalition is None
        assert started == {"blue", "red"}
        assert result.coalition("blue")[-1].status is StrategicCycleStatus.MISSION_CHANGED
        assert result.coalition("red")[-1].status is StrategicCycleStatus.MISSION_CHANGED
        assert all(cycle.mission_generation == 0 for cycle in result.cycles)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("stage", "boundary"),
    [
        ("readiness", "command_error"),
        ("recommendation", "command_error"),
        ("readiness", "generation_changed"),
        ("recommendation", "generation_changed"),
        ("readiness", "blocked_readiness"),
    ],
)
def test_mission_end_during_decision_stops_both_workers(stage: str, boundary: str) -> None:
    async def scenario() -> None:
        recommendation, activations = _recommendation(_decision("blue", "Target"))
        client = _Client(recommendation, activations)
        calls = []

        class BlockedReadiness(_Readiness):
            def require_ready(self):
                raise ValueError("mission state has been cleared")

        async def end_mission(*args, **kwargs):
            calls.append(stage)
            await asyncio.sleep(0)
            if boundary == "command_error":
                # The response wins the race with the passive event watcher.
                raise DcsMissionEndedError("DCS mission ended")
            client.state.mission_generation = 1
            if boundary == "blocked_readiness":
                return BlockedReadiness(client)
            raise RuntimeError("request interrupted at mission boundary")

        readiness_provider = end_mission
        if stage == "recommendation":
            readiness_provider = lambda: asyncio.sleep(0, result=_Readiness(client))
            client.recommend_bilateral_strategy = end_mission
        coordinator = BilateralConflictCoordinator(
            client,
            readiness_provider,
            StrategicCoordinatorConfig(poll_interval_s=0.01, retain_audit=False),
        )
        result = await asyncio.wait_for(coordinator.run_until_mission_end(), timeout=1.0)

        assert calls == [stage]
        assert client.activation_calls == []
        assert coordinator.cooldowns == ()
        for coalition in ("blue", "red"):
            assert result.coalition(coalition)[-1].status is StrategicCycleStatus.MISSION_CHANGED
        assert all(cycle.mission_generation == 0 for cycle in result.cycles)

    asyncio.run(scenario())


def test_decision_error_without_mission_boundary_is_not_hidden() -> None:
    async def scenario() -> None:
        recommendation, activations = _recommendation(_decision("blue", "Target"))
        client = _Client(recommendation, activations)

        async def broken_readiness():
            raise RuntimeError("invalid scenario data")

        coordinator = BilateralConflictCoordinator(client, broken_readiness)
        with pytest.raises(RuntimeError, match="invalid scenario data"):
            await coordinator.run_cycle("blue")
        assert client.activation_calls == []

    asyncio.run(scenario())


def test_coordinator_formatters_distinguish_bounded_and_mission_runs() -> None:
    pair = _decision("blue", "Formatting target")
    recommendation, _ = _recommendation(pair)
    cycle = StrategicCoalitionCycle(
        coalition="blue",
        cycle_number=2,
        mission_generation=4,
        started_mission_time=125.0,
        completed_mission_time=130.0,
        status=StrategicCycleStatus.NO_SELECTION,
        recommendation=recommendation,
        reason="all candidates are cooling down",
    )
    result = BilateralConflictRun(
        mission_generation=4,
        requested_cycles_per_coalition=None,
        cycles=(cycle,),
    )

    cycle_text = format_strategic_coalition_cycle(cycle)
    run_text = format_bilateral_conflict_run(result)

    assert "decisions=1/0/0 (selected/deferred/rejected)" in cycle_text
    assert "reason=all candidates are cooling down" in cycle_text
    assert "requested_cycles=until_mission_end" in run_text
    assert "no_selection=1" in run_text


def test_observation_interrupts_idle_backoff_without_repeated_readiness(monkeypatch):
    wall = [0.0]
    monkeypatch.setattr("moosebridge.strategic_coordinator.time", SimpleNamespace(monotonic=lambda: wall[0]))

    async def scenario():
        recommendation = BilateralStrategicRecommendation(0, 100, "war", tuple(
            StrategicDecisionPortfolio(side, 100, ()) for side in ("blue", "red")
        ))
        client = _Client(recommendation, {})
        changes = []
        observations = []

        async def observe():
            observations.append(wall[0])
            result = ConflictObservation(0, client.state.clock.mission_time, tuple(changes))
            changes.clear()
            return result

        coordinator = BilateralConflictCoordinator(
            client, lambda: asyncio.sleep(0, result=_Readiness(client)),
            StrategicCoordinatorConfig(poll_interval_s=2, reaction_interval_s=5),
            observation_provider=observe,
        )
        for side in ("blue", "red"):
            assert (await coordinator.run_cycle(side)).status is StrategicCycleStatus.NO_SELECTION
        assert len(observations) == 1  # Both workers share one observer poll.
        for second in (2, 4):
            wall[0] = second
            for side in ("blue", "red"):
                assert await coordinator.run_cycle(side) is None
        assert coordinator.readiness_refresh_count == 2
        wall[0] = 6
        changes.extend([("blue", "intel.new_contact")] * 20)
        cycle = await coordinator.run_cycle("blue")
        assert cycle.trigger == "intel.new_contact"
        assert "trigger=intel.new_contact" in format_strategic_coalition_cycle(cycle)
        assert client.server.records[-1][1]["trigger"] == "intel.new_contact"
        assert await coordinator.run_cycle("red") is None
        wall[0] = 8
        changes.append(("blue", "situation_changed"))
        assert await coordinator.run_cycle("blue") is None  # Reaction burst is coalesced.
        wall[0] = 12
        assert (await coordinator.run_cycle("blue")).trigger == "situation_changed"
        assert await coordinator.run_cycle("blue") is None
        assert coordinator.readiness_refresh_count == 4
        wall[0] = 14
        client.state.clock = DcsTime(mission_time=1000)
        assert (await coordinator.run_cycle("red")).trigger == "cadence"
        assert coordinator.readiness_refresh_count == 5

    asyncio.run(scenario())


def test_observation_reaction_keeps_restored_candidate_cooldown(monkeypatch):
    wall = [0.0]
    monkeypatch.setattr("moosebridge.strategic_coordinator.time", SimpleNamespace(monotonic=lambda: wall[0]))

    async def scenario():
        pair = _decision("blue", "Target")
        recommendation, activations = _recommendation(pair)
        client = _Client(recommendation, activations)
        coordinator = BilateralConflictCoordinator(
            client, lambda: asyncio.sleep(0, result=_Readiness(client)),
        )
        await coordinator.run_cycle("blue")
        client.server.query_records = [
            {"record_type": kind, "payload": payload} for kind, payload in client.server.records
        ]
        restored = BilateralConflictCoordinator(
            client, lambda: asyncio.sleep(0, result=_Readiness(client)),
            observation_provider=lambda: asyncio.sleep(0, result=ConflictObservation(
                0, 100, (("blue", "observation_started"),),
            )),
        )
        await restored._load_audit_state()
        cycle = await restored.run_cycle("blue")
        assert cycle.cycle_number == 2
        assert cycle.status is StrategicCycleStatus.NO_SELECTION
        assert cycle.trigger == "observation_started"
        assert client.activation_calls == [pair[0].candidate_id]
        assert client.excluded_calls[-1]["blue"] == {pair[0].candidate_id}
        assert await restored.run_cycle("blue") is None
        assert restored.readiness_refresh_count == 1

    asyncio.run(scenario())


def test_mission_end_during_observed_idle_stops_without_another_readiness():
    async def scenario():
        recommendation = BilateralStrategicRecommendation(0, 100, "war", tuple(
            StrategicDecisionPortfolio(side, 100, ()) for side in ("blue", "red")
        ))
        client = _Client(recommendation, {})
        cycles = []

        async def observe():
            if len(cycles) >= 2:
                raise DcsMissionEndedError("mission ended while idle")
            return ConflictObservation(0, 100)

        coordinator = BilateralConflictCoordinator(
            client, lambda: asyncio.sleep(0, result=_Readiness(client)),
            StrategicCoordinatorConfig(poll_interval_s=0.001), observation_provider=observe,
        )
        result = await asyncio.wait_for(coordinator.run_until_mission_end(on_cycle=cycles.append), 1)
        assert coordinator.readiness_refresh_count == 2
        assert client.activation_calls == []
        for side in ("blue", "red"):
            assert result.coalition(side)[-1].status is StrategicCycleStatus.MISSION_CHANGED

    asyncio.run(scenario())


@pytest.mark.parametrize("fail", [False, True])
def test_observer_runs_during_execution_and_failure_cancels_workers(fail):
    async def scenario():
        recommendation, activations = _recommendation(
            _decision("blue", "Blue target"), _decision("red", "Red target"),
        )
        client = _Client(recommendation, activations)
        started = set()
        finished = set()
        observed = asyncio.Event()

        async def execute(coalition):
            started.add(coalition)
            try:
                await observed.wait()
            finally:
                finished.add(coalition)

        async def observe():
            if len(started) == 2:
                if fail:
                    raise RuntimeError("observation transport failed")
                observed.set()
                return ConflictObservation(0, 100, (("blue", "situation_changed"),))
            return ConflictObservation(0, 100)

        client.execute_probe = execute
        coordinator = BilateralConflictCoordinator(
            client, lambda: asyncio.sleep(0, result=_Readiness(client)),
            StrategicCoordinatorConfig(poll_interval_s=0.001), observation_provider=observe,
        )
        if fail:
            with pytest.raises(RuntimeError, match="observation transport failed"):
                await asyncio.wait_for(coordinator.run(cycles_per_coalition=1), 1)
        else:
            await asyncio.wait_for(coordinator.run(cycles_per_coalition=1), 1)
            assert observed.is_set()
        assert finished == {"blue", "red"}
        assert len(client.activation_calls) == 2

    asyncio.run(scenario())


@pytest.mark.parametrize("stage", ["readiness", "recommendation", "activation"])
@pytest.mark.parametrize("boundary_source", ["observation", "passive_event"])
def test_slow_planning_does_not_block_observation_or_mission_end(stage, boundary_source):
    async def scenario():
        recommendation, activations = _recommendation(_decision("blue", "Target"))
        client = _Client(recommendation, activations)
        started = asyncio.Event()
        mission_end = asyncio.Event()
        drained = asyncio.Event()
        polls_during_planning = []
        samples_during_planning = []
        executions = []

        async def slow(*args, **kwargs):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                drained.set()

        async def readiness():
            return _Readiness(client)

        if stage == "readiness":
            readiness = slow
        elif stage == "recommendation":
            client.recommend_bilateral_strategy = slow
        else:
            client.activate_strategic_decision = slow

        class Monitor(ConflictSituationMonitor):
            def __init__(self):
                pass

            async def poll(self):
                if started.is_set():
                    polls_during_planning.append(len(polls_during_planning))
                    if len(polls_during_planning) >= 3:
                        if boundary_source == "observation":
                            raise DcsMissionEndedError("mission ended during slow planning")
                        mission_end.set()
                    return ConflictObservation(0, 120, (("blue", "intel.new_contact"),))
                return ConflictObservation(0, 100)

            async def sample(self):
                if started.is_set():
                    samples_during_planning.append(True)
                return ConflictObservation(0, 100)

        async def cursor():
            return "cursor"

        async def wait_event(*args, **kwargs):
            await mission_end.wait()
            return {"event": "mission.ended"}  # Even before the local generation updates.

        client.server.event_cursor = cursor
        client.server.wait_for_event = wait_event

        async def execute(coalition):
            executions.append(coalition)

        client.execute_probe = execute
        coordinator = BilateralConflictCoordinator(
            client, readiness, StrategicCoordinatorConfig(poll_interval_s=0.001),
            observation_provider=Monitor(),
        )
        result = await asyncio.wait_for(coordinator.run_until_mission_end(), 1)
        assert len(polls_during_planning) >= 3
        assert not samples_during_planning  # Snapshot batches stay behind the planning boundary.
        assert drained.is_set()
        assert not executions
        assert all(result.coalition(side)[-1].status is StrategicCycleStatus.MISSION_CHANGED for side in ("blue", "red"))

    asyncio.run(scenario())


def test_change_arriving_during_readiness_remains_pending(monkeypatch):
    wall = [0.0]
    monkeypatch.setattr("moosebridge.strategic_coordinator.time", SimpleNamespace(monotonic=lambda: wall[0]))

    async def scenario():
        recommendation, activations = _recommendation(_decision("blue", "Target"))
        client = _Client(recommendation, activations)
        started, release = asyncio.Event(), asyncio.Event()

        async def readiness():
            started.set()
            await release.wait()
            return _Readiness(client)

        async def observe():
            reason = "observation_started" if wall[0] == 0 else "intel.new_contact"
            return ConflictObservation(0, 100, (("blue", reason),))

        coordinator = BilateralConflictCoordinator(client, readiness, observation_provider=observe)
        cycle_task = asyncio.create_task(coordinator.run_cycle("blue"))
        await asyncio.wait_for(started.wait(), 1)
        wall[0] = 10
        await asyncio.wait_for(coordinator._observe(), 1)
        release.set()
        cycle = await cycle_task
        assert cycle.trigger == "observation_started"
        assert coordinator._pending_changes == {"blue": "intel.new_contact"}

    asyncio.run(scenario())
