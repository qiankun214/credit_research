"""Tests for the dual-middle round-robin scheduling model."""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import random

import pytest
import simpy

from credit_sim.scheduler import (
    MarkedPacket,
    ProcessMark,
    RoundRobinScheduler,
    SchedulerCreditSimulation,
    SchedulerSimulationConfig,
    SchedulerSimulationRecorder,
)


A = ProcessMark.MIDDLE_A
B = ProcessMark.MIDDLE_B


def test_process_mark_helpers_and_marked_packet_normalization() -> None:
    assert A.other() is B
    assert B.other() is A
    assert ProcessMark.parse("middle_a") is A
    assert MarkedPacket(0, 1, "middle_b").process_mark is B

    for value in ("unknown", "A", None):
        with pytest.raises(ValueError):
            ProcessMark.parse(value)  # type: ignore[arg-type]


def test_marked_packets_take_configured_middle_and_share_output() -> None:
    """Marks pick different middle delays; the single output serves Data."""
    config = SchedulerSimulationConfig(
        packet_sizes=(2, 1, 3),
        process_marks=(A, "middle_b", "middle_a"),
        initial_credits=6,
        middle_a_delay_cycles=1,
        middle_b_delay_cycles=4,
        data_service_cycles=2,
    )

    result = SchedulerCreditSimulation(config).run()

    assert [(record.packet_id, record.process_mark, record.send_cycle) for record in result.sends] == [
        (0, A, 0),
        (1, B, 1),
        (2, A, 2),
    ]
    # No backpressure: delivery is exactly send_cycle plus the marked delay.
    assert [(r.packet_id, r.process_mark, r.delivery_cycle) for r in result.middle_deliveries] == [
        (0, A, 1),
        (2, A, 3),
        (1, B, 5),
    ]
    assert [(r.packet_id, r.grant_cycle) for r in result.scheduler_grants] == [
        (0, 1),
        (2, 3),
        (1, 5),
    ]
    # P0 (2 Data), P2 (3 Data), then P1 (1 Data), each Data occupies S=2.
    assert [
        (r.packet_id, r.data_index, r.start_cycle, r.end_cycle)
        for r in result.data_outputs
    ] == [
        (0, 0, 1, 3),
        (0, 1, 3, 5),
        (2, 0, 5, 7),
        (2, 1, 7, 9),
        (2, 2, 9, 11),
        (1, 0, 11, 13),
    ]
    assert result.initial_credits == 6
    assert result.final_credits == 6
    assert result.makespan == 13
    assert result.rr_start_mark is A
    assert result.credit_history == (4, 3, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6)


def test_rr_alternates_between_nonempty_paths() -> None:
    """Three A and two B arrivals pile up; RR interleaves them."""
    config = SchedulerSimulationConfig(
        packet_sizes=(1, 1, 1, 1, 1),
        process_marks=(A, A, A, B, B),
        initial_credits=5,
        middle_a_delay_cycles=3,
        middle_b_delay_cycles=1,
        data_service_cycles=1,
    )

    result = SchedulerCreditSimulation(config).run()

    assert [(r.packet_id, r.delivery_cycle) for r in result.middle_deliveries] == [
        (0, 3),
        (1, 4),
        (3, 4),
        (2, 5),
        (4, 5),
    ]
    # At cycle 4 both A's P1 and B's P3 wait. P0 just consumed A's
    # preference, so P3 wins; at cycle 5 A's P1 wins by rotation.
    assert [(r.packet_id, r.process_mark, r.grant_cycle) for r in result.scheduler_grants] == [
        (0, A, 3),
        (3, B, 4),
        (1, A, 5),
        (4, B, 6),
        (2, A, 7),
    ]
    assert [(r.packet_id, r.start_cycle, r.end_cycle) for r in result.data_outputs] == [
        (0, 3, 4),
        (3, 4, 5),
        (1, 5, 6),
        (4, 6, 7),
        (2, 7, 8),
    ]
    assert result.makespan == 8
    assert result.final_credits == 5


class _TwoWayTieSimulation:
    """Two one-Data Packets arrive together at cycle 2 for every start mark."""

    CONFIG = SchedulerSimulationConfig(
        packet_sizes=(1, 1),
        # P0 was sent first on B, P1 second on A, but both arrive at cycle 2.
        process_marks=("middle_b", "middle_a"),
        initial_credits=2,
        middle_a_delay_cycles=1,
        middle_b_delay_cycles=2,
        data_service_cycles=1,
    )


@pytest.mark.parametrize(
    ("start_mark", "expected_ids"),
    [(A, [1, 0]), (B, [0, 1]), ("middle_a", [1, 0]), ("middle_b", [0, 1])],
)
def test_rr_start_mark_controls_tie_break_and_auto_rotates(
    start_mark: ProcessMark | str, expected_ids: list[int]
) -> None:
    config = replace(_TwoWayTieSimulation.CONFIG, rr_start_mark=start_mark)

    result = SchedulerCreditSimulation(config).run()

    assert [(r.packet_id, r.grant_cycle) for r in result.scheduler_grants] == [
        (expected_ids[0], 2),
        (expected_ids[1], 3),
    ]
    assert [(r.packet_id, r.start_cycle, r.end_cycle) for r in result.data_outputs] == [
        (expected_ids[0], 2, 3),
        (expected_ids[1], 3, 4),
    ]
    assert result.rr_start_mark == (
        start_mark if isinstance(start_mark, ProcessMark) else ProcessMark(start_mark)
    )
    assert result.makespan == 4
    assert result.final_credits == 2


def test_empty_preferred_queue_is_skipped_without_idling() -> None:
    config = SchedulerSimulationConfig(
        packet_sizes=(1, 1, 1),
        process_marks=(B, B, A),
        initial_credits=3,
        middle_a_delay_cycles=5,
        middle_b_delay_cycles=0,
        data_service_cycles=1,
        rr_start_mark=A,
    )

    result = SchedulerCreditSimulation(config).run()

    assert [(r.packet_id, r.grant_cycle) for r in result.scheduler_grants] == [
        (0, 0),
        (1, 1),
        (2, 7),
    ]
    assert [(r.packet_id, r.delivery_cycle) for r in result.middle_deliveries] == [
        (0, 0),
        (1, 1),
        (2, 7),
    ]
    assert [(r.packet_id, r.start_cycle, r.end_cycle) for r in result.data_outputs] == [
        (0, 0, 1),
        (1, 1, 2),
        (2, 7, 8),
    ]
    assert result.makespan == 8


def test_credit_wait_and_data_completions_drive_sends() -> None:
    """Sender waits for Output's per-Data releases; the RR pointer also applies."""
    config = SchedulerSimulationConfig(
        packet_sizes=(2, 1, 1),
        process_marks=(A, B, A),
        initial_credits=2,
        middle_a_delay_cycles=1,
        middle_b_delay_cycles=2,
        data_service_cycles=1,
    )

    result = SchedulerCreditSimulation(config).run()

    assert [(r.packet_id, r.send_cycle) for r in result.sends] == [
        (0, 0),
        (1, 2),
        (2, 3),
    ]
    assert [(r.packet_id, r.delivery_cycle) for r in result.middle_deliveries] == [
        (0, 1),
        (1, 4),
        (2, 4),
    ]
    # After P0 (A), preference is B; both are available at cycle 4.
    assert [(r.packet_id, r.grant_cycle) for r in result.scheduler_grants] == [
        (0, 1),
        (1, 4),
        (2, 5),
    ]
    assert [
        (r.packet_id, r.data_index, r.start_cycle, r.end_cycle)
        for r in result.data_outputs
    ] == [
        (0, 0, 1, 2),
        (0, 1, 2, 3),
        (1, 0, 4, 5),
        (2, 0, 5, 6),
    ]
    assert result.final_credits == 2
    assert result.credit_history == (0, 0, 0, 0, 0, 1, 2)
    assert result.makespan == 6


def test_scheduler_waits_for_output_slot_and_grants_one_per_cycle() -> None:
    """Directly exercise a full output FIFO and the next grant cycle."""
    env = simpy.Environment()
    fifo_a = simpy.Store(env)
    fifo_b = simpy.Store(env)
    output = simpy.Store(env, capacity=1)
    recorder = SchedulerSimulationRecorder()
    scheduler = RoundRobinScheduler(
        env,
        fifo_a,
        fifo_b,
        output,
        recorder,
        initial_mark=A,
    )
    # Preload before start: A holds P0, P2; B holds P1. Preference starts at A.
    fifo_a.put(MarkedPacket(0, 1, A))
    fifo_a.put(MarkedPacket(2, 1, A))
    fifo_b.put(MarkedPacket(1, 1, B))
    scheduler.start()

    consumed: list[tuple[int, int]] = []

    def drain() -> simpy.events.Event:
        yield env.timeout(2)
        first = yield output.get()
        consumed.append((first.packet_id, int(env.now)))
        yield env.timeout(3)
        second = yield output.get()
        consumed.append((second.packet_id, int(env.now)))

    env.process(drain())
    env.run()

    result = recorder.build_result(
        initial_credits=0,
        final_credits=0,
        makespan=int(env.now),
        rr_start_mark=A,
    )
    # P0 succeeds at t=0. The scheduler commits P1 at t=1 but its put blocks
    # until t=2. P2 is picked only at the next grant opportunity, t=3, and
    # its put blocks until t=5.
    assert [(r.packet_id, r.grant_cycle) for r in result.scheduler_grants] == [
        (0, 0),
        (1, 2),
        (2, 5),
    ]
    assert consumed == [(0, 2), (1, 5)]
    assert [packet.packet_id for packet in output.items] == [2]


def _base_config(**changes: object) -> SchedulerSimulationConfig:
    config = SchedulerSimulationConfig(
        packet_sizes=(1, 1),
        process_marks=(A, B),
        initial_credits=2,
        middle_a_delay_cycles=1,
        middle_b_delay_cycles=3,
        data_service_cycles=1,
    )
    return replace(config, **changes)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"packet_sizes": ()}, "positive integers"),
        ({"packet_sizes": (1, 0)}, "positive integers"),
        ({"packet_sizes": (1, True)}, "positive integers"),
        ({"process_marks": (A,)}, "same length"),
        ({"process_marks": (A, "middle_c")}, r"process_marks\[1\]"),
        ({"process_marks": (A, 0)}, r"process_marks\[1\]"),
        ({"initial_credits": -1}, "non-negative integer"),
        ({"initial_credits": 0}, "at least the largest"),
        ({"middle_a_delay_cycles": -1}, "middle_a_delay_cycles"),
        ({"middle_b_delay_cycles": -1}, "middle_b_delay_cycles"),
        ({"middle_b_delay_cycles": 1}, "must differ"),
        ({"data_service_cycles": 0}, "data_service_cycles"),
        ({"data_service_cycles": True}, "data_service_cycles"),
        ({"rr_start_mark": "middle_c"}, "rr_start_mark"),
        ({"rr_start_mark": 0}, "rr_start_mark"),
    ],
)
def test_invalid_model_configuration_is_rejected(
    changes: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        SchedulerCreditSimulation(_base_config(**changes)).run()


@pytest.mark.parametrize(
    "field",
    [
        "sender_middle_a_fifo_capacity",
        "sender_middle_b_fifo_capacity",
        "middle_a_scheduler_fifo_capacity",
        "middle_b_scheduler_fifo_capacity",
        "scheduler_output_fifo_capacity",
    ],
)
@pytest.mark.parametrize("invalid", [0, -2, True])
def test_invalid_fifo_capacity_is_rejected(field: str, invalid: object) -> None:
    with pytest.raises(ValueError, match=field):
        SchedulerCreditSimulation(
            _base_config(**{field: invalid})
        ).run()


def test_all_positive_fifo_capacities_still_conserve_credits() -> None:
    config = SchedulerSimulationConfig(
        packet_sizes=(1, 2, 1, 1),
        process_marks=(A, B, B, A),
        initial_credits=3,
        middle_a_delay_cycles=2,
        middle_b_delay_cycles=1,
        data_service_cycles=2,
        sender_middle_a_fifo_capacity=1,
        sender_middle_b_fifo_capacity=1,
        middle_a_scheduler_fifo_capacity=1,
        middle_b_scheduler_fifo_capacity=1,
        scheduler_output_fifo_capacity=1,
    )

    result = SchedulerCreditSimulation(config).run()

    assert len(result.sends) == len(result.middle_deliveries) == 4
    assert len(result.scheduler_grants) == 4
    assert len(result.data_outputs) == 5
    assert [r.packet_id for r in result.scheduler_grants] != []
    assert result.final_credits == 3
    assert result.makespan == result.data_outputs[-1].end_cycle


def test_result_serializes_route_events_to_json(tmp_path: Path) -> None:
    config = SchedulerSimulationConfig(
        packet_sizes=(2, 1),
        process_marks=("middle_b", "middle_a"),
        initial_credits=2,
        middle_a_delay_cycles=1,
        middle_b_delay_cycles=2,
        data_service_cycles=1,
        rr_start_mark="middle_b",
    )
    result = SchedulerCreditSimulation(config).run()
    payload = json.loads(result.to_json())

    assert payload["rr_start_mark"] == "middle_b"
    assert payload["initial_credits"] == 2
    assert payload["final_credits"] == 2
    assert payload["makespan"] == result.makespan
    assert payload["credit_history"] == list(result.credit_history)
    assert payload["sends"] == [
        {"packet_id": 0, "process_mark": "middle_b", "send_cycle": 0},
        {"packet_id": 1, "process_mark": "middle_a", "send_cycle": 3},
    ]
    assert payload["middle_deliveries"] == [
        {
            "packet_id": record.packet_id,
            "process_mark": record.process_mark.value,
            "delivery_cycle": record.delivery_cycle,
        }
        for record in result.middle_deliveries
    ]
    assert payload["scheduler_grants"] == [
        {
            "packet_id": record.packet_id,
            "process_mark": record.process_mark.value,
            "grant_cycle": record.grant_cycle,
        }
        for record in result.scheduler_grants
    ]
    assert payload["data_outputs"] == [
        {
            "packet_id": record.packet_id,
            "data_index": record.data_index,
            "start_cycle": record.start_cycle,
            "end_cycle": record.end_cycle,
        }
        for record in result.data_outputs
    ]
    assert payload["output_bandwidth"] == result.output_bandwidth.to_dict()
    assert payload["data_outputs"][0]["start_cycle"] == 2

    destination = tmp_path / "scheduler-result.json"
    written = result.save_json(destination)
    assert written == destination
    raw = destination.read_text(encoding="utf-8")
    assert raw.endswith("\n")
    assert json.loads(raw) == payload


@pytest.mark.parametrize("seed", range(20))
def test_random_runs_obey_rr_and_output_invariants(seed: int) -> None:
    rng = random.Random(20261220 + seed)
    packet_count = rng.randint(2, 9)
    sizes = tuple(rng.randint(1, 4) for _ in range(packet_count))
    marks = tuple(rng.choice((A, B)) for _ in range(packet_count))
    delay_a = rng.randint(0, 4)
    delay_b = rng.choice([value for value in range(0, 6) if value != delay_a])
    credits = rng.randint(max(sizes), max(sizes) + 5)
    service = rng.randint(1, 3)
    start = rng.choice((A, B))
    config = SchedulerSimulationConfig(
        packet_sizes=sizes,
        process_marks=marks,
        initial_credits=credits,
        middle_a_delay_cycles=delay_a,
        middle_b_delay_cycles=delay_b,
        data_service_cycles=service,
        rr_start_mark=start,
    )

    result = SchedulerCreditSimulation(config).run()

    # Shared send counts and path preservation.
    assert [r.packet_id for r in result.sends] == list(range(packet_count))
    assert [r.process_mark for r in result.sends] == list(marks)
    assert sorted(r.packet_id for r in result.middle_deliveries) == list(
        range(packet_count)
    )
    assert sorted(r.packet_id for r in result.scheduler_grants) == list(
        range(packet_count)
    )
    delays = {A: delay_a, B: delay_b}
    sends = {r.packet_id: r for r in result.sends}
    for record in result.middle_deliveries:
        assert record.delivery_cycle == (
            sends[record.packet_id].send_cycle + delays[record.process_mark]
        )

    # At most one grant in each cycle.
    grant_cycles = [record.grant_cycle for record in result.scheduler_grants]
    assert grant_cycles == sorted(grant_cycles)
    assert len(set(grant_cycles)) == len(grant_cycles)

    # With unbounded FIFOs, RR is work-conserving and exactly matches the
    # queue availability at each grant cycle. The pointer starts at start and
    # moves to the other mark only after a grant.
    pointer = start
    ready_at: dict[ProcessMark, list[int]] = {A: [], B: []}
    for record in result.middle_deliveries:
        ready_at[record.process_mark].append(record.delivery_cycle)
    for grant in result.scheduler_grants:
        other = pointer.other()
        available = [
            mark
            for mark in (pointer, other)
            if ready_at[mark] and ready_at[mark][0] <= grant.grant_cycle
        ]
        assert available
        expected = pointer if pointer in available else other
        assert grant.process_mark is expected
        ready_at[expected].pop(0)
        pointer = expected.other()

    # Output order equals grant order, serves Data serially at S, starts in
    # the grant cycle when idle, and releases exactly one real Credit each.
    expected_outputs: list[tuple[int, int, int, int]] = []
    cursor = 0
    for grant in result.scheduler_grants:
        for data_index in range(sizes[grant.packet_id]):
            start_cycle = max(grant.grant_cycle, cursor)
            end_cycle = start_cycle + service
            expected_outputs.append(
                (grant.packet_id, data_index, start_cycle, end_cycle)
            )
            cursor = end_cycle
    assert [
        (r.packet_id, r.data_index, r.start_cycle, r.end_cycle)
        for r in result.data_outputs
    ] == expected_outputs
    assert result.makespan == cursor

    # Every acquired Credit is returned once per Data, and history covers
    # every cycle including zero.
    assert result.initial_credits == credits
    assert result.final_credits == credits
    assert len(result.credit_history) == result.makespan + 1
    assert result.credit_history[-1] == credits
    assert all(0 <= balance <= credits for balance in result.credit_history)
