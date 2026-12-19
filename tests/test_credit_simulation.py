"""Unit tests for the Credit flow-control simulation."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import FrozenInstanceError
import json
import random

import pytest
import simpy

import credit_sim
from credit_sim import (
    CreditSimulation,
    DataOutputRecord,
    Packet,
    PacketArrivalRecord,
    PacketSendRecord,
    PrechargeRefundRecord,
    SimulationConfig,
    SimulationResult,
    TimedPacket,
)
from credit_sim.credit import CreditPool
from credit_sim.middle import MiddleLayer
from credit_sim.simulation import SimulationRecorder


def run_config(
    packet_sizes: tuple[int, ...],
    initial_credits: int,
    link_delay_cycles: int,
    data_service_cycles: int,
    sender_middle_fifo_capacity: int,
    middle_output_fifo_capacity: int,
) -> SimulationResult:
    config = SimulationConfig(
        packet_sizes=packet_sizes,
        initial_credits=initial_credits,
        link_delay_cycles=link_delay_cycles,
        data_service_cycles=data_service_cycles,
        sender_middle_fifo_capacity=sender_middle_fifo_capacity,
        middle_output_fifo_capacity=middle_output_fifo_capacity,
    )
    return CreditSimulation(config).run()


def expected_result(
    config: SimulationConfig,
    send_cycles: tuple[int, ...],
    arrival_cycles: tuple[int, ...],
    output_intervals: tuple[tuple[int, int], ...],
    makespan: int,
) -> SimulationResult:
    sends = tuple(
        PacketSendRecord(packet_id=packet_id, send_cycle=cycle)
        for packet_id, cycle in enumerate(send_cycles)
    )
    arrivals = tuple(
        PacketArrivalRecord(packet_id=packet_id, arrival_cycle=cycle)
        for packet_id, cycle in enumerate(arrival_cycles)
    )
    data_ids = [
        (packet_id, data_index)
        for packet_id, data_count in enumerate(config.packet_sizes)
        for data_index in range(data_count)
    ]
    data_outputs = tuple(
        DataOutputRecord(
            packet_id=packet_id,
            data_index=data_index,
            start_cycle=start_cycle,
            end_cycle=end_cycle,
        )
        for (packet_id, data_index), (start_cycle, end_cycle) in zip(
            data_ids, output_intervals, strict=True
        )
    )

    sends_by_cycle: dict[int, list[int]] = {}
    for packet_id, send_cycle in enumerate(send_cycles):
        sends_by_cycle.setdefault(send_cycle, []).append(packet_id)
    completions_by_cycle: dict[int, int] = {}
    for _, end_cycle in output_intervals:
        completions_by_cycle[end_cycle] = completions_by_cycle.get(end_cycle, 0) + 1

    credit_history: list[int] = []
    balance = config.initial_credits
    for cycle in range(makespan + 1):
        balance += completions_by_cycle.get(cycle, 0)
        for packet_id in sends_by_cycle.get(cycle, []):
            balance -= config.packet_sizes[packet_id]
        credit_history.append(balance)

    return SimulationResult(
        sends=sends,
        arrivals=arrivals,
        data_outputs=data_outputs,
        initial_credits=config.initial_credits,
        final_credits=config.initial_credits,
        makespan=makespan,
        credit_history=tuple(credit_history),
    )


def assert_invariants(
    result: SimulationResult,
    config: SimulationConfig,
    *,
    expect_exact_delay: bool = False,
) -> None:
    """Replay the result and check completeness, ordering, timing, and credits."""
    packet_count = len(config.packet_sizes)
    assert result.initial_credits == config.initial_credits

    assert len(result.sends) == packet_count
    assert len(result.arrivals) == packet_count
    assert [record.packet_id for record in result.sends] == list(range(packet_count))
    assert [record.packet_id for record in result.arrivals] == list(range(packet_count))

    send_cycles = [record.send_cycle for record in result.sends]
    arrival_cycles = [record.arrival_cycle for record in result.arrivals]
    assert all(a < b for a, b in zip(send_cycles, send_cycles[1:]))
    assert all(a < b for a, b in zip(arrival_cycles, arrival_cycles[1:]))

    expected_data_ids = [
        (packet_id, data_index)
        for packet_id, data_count in enumerate(config.packet_sizes)
        for data_index in range(data_count)
    ]
    actual_data_ids = [
        (record.packet_id, record.data_index) for record in result.data_outputs
    ]
    assert actual_data_ids == expected_data_ids

    arrivals_by_packet = {
        record.packet_id: record.arrival_cycle for record in result.arrivals
    }
    previous_end = 0
    for record in result.data_outputs:
        assert record.end_cycle == record.start_cycle + config.data_service_cycles
        assert record.start_cycle >= arrivals_by_packet[record.packet_id]
        if record.data_index == 0:
            assert record.start_cycle == max(
                previous_end, arrivals_by_packet[record.packet_id]
            )
        else:
            assert record.start_cycle == previous_end
        assert record.start_cycle >= previous_end
        previous_end = record.end_cycle

    assert result.makespan == previous_end
    assert result.final_credits == config.initial_credits

    for send, arrival in zip(result.sends, result.arrivals, strict=True):
        earliest_arrival = send.send_cycle + config.link_delay_cycles
        assert arrival.arrival_cycle >= earliest_arrival
        if expect_exact_delay:
            assert arrival.arrival_cycle == earliest_arrival

    sends_by_cycle: dict[int, list[PacketSendRecord]] = {}
    for send in result.sends:
        sends_by_cycle.setdefault(send.send_cycle, []).append(send)

    completions_by_cycle: dict[int, int] = {}
    for output in result.data_outputs:
        completions_by_cycle[output.end_cycle] = (
            completions_by_cycle.get(output.end_cycle, 0) + 1
        )

    balance = config.initial_credits
    sent_data_count = 0
    completed_data_count = 0
    credit_history: list[int] = []

    # Within a cycle, completions and credit returns precede Sender deductions.
    for cycle in range(result.makespan + 1):
        completed_now = completions_by_cycle.get(cycle, 0)
        balance += completed_now
        completed_data_count += completed_now

        for send in sends_by_cycle.get(cycle, []):
            packet_size = config.packet_sizes[send.packet_id]
            assert balance >= packet_size
            balance -= packet_size
            sent_data_count += packet_size

        in_flight_data_count = sent_data_count - completed_data_count
        assert 0 <= balance <= config.initial_credits
        assert balance + in_flight_data_count == config.initial_credits
        credit_history.append(balance)

    assert balance == result.final_credits
    assert result.credit_history == tuple(credit_history)
    assert len(result.credit_history) == result.makespan + 1


@pytest.mark.parametrize(
    (
        "packet_sizes",
        "initial_credits",
        "link_delay_cycles",
        "data_service_cycles",
        "cin",
        "cout",
        "send_cycles",
        "arrival_cycles",
        "output_intervals",
        "makespan",
    ),
    [
        pytest.param(
            (2,),
            2,
            3,
            2,
            -1,
            -1,
            (0,),
            (3,),
            ((3, 5), (5, 7)),
            7,
            id="single-packet",
        ),
        pytest.param(
            (1, 2, 1),
            4,
            1,
            1,
            -1,
            -1,
            (0, 1, 2),
            (1, 2, 3),
            ((1, 2), (2, 3), (3, 4), (4, 5)),
            5,
            id="sender-one-packet-per-cycle",
        ),
        pytest.param(
            (2, 3, 1),
            3,
            2,
            2,
            -1,
            2,
            (0, 6, 10),
            (2, 8, 12),
            ((2, 4), (4, 6), (8, 10), (10, 12), (12, 14), (14, 16)),
            16,
            id="specification-example",
        ),
        pytest.param(
            (1, 1, 1),
            3,
            2,
            1,
            -1,
            -1,
            (0, 1, 2),
            (2, 3, 4),
            ((2, 3), (3, 4), (4, 5)),
            5,
            id="queued-packets-wait-only-the-remainder",
        ),
        pytest.param(
            (1, 1),
            2,
            0,
            2,
            -1,
            -1,
            (0, 1),
            (0, 1),
            ((0, 2), (2, 4)),
            4,
            id="zero-delay-still-paces-arrivals",
        ),
        pytest.param(
            (1, 1, 1, 1),
            4,
            0,
            5,
            -1,
            2,
            (0, 1, 2, 3),
            (0, 1, 2, 5),
            ((0, 5), (5, 10), (10, 15), (15, 20)),
            20,
            id="output-fifo-capacity-two",
        ),
            pytest.param(
                (1, 1, 1, 1),
                4,
                5,
                1,
                1,
                -1,
                (0, 1, 2, 3),
                (5, 6, 7, 8),
                ((5, 6), (6, 7), (7, 8), (8, 9)),
                9,
                id="input-fifo-capacity-one",
            ),
    ],
)
def test_documented_scenarios_match_exact_timeline(
    packet_sizes: tuple[int, ...],
    initial_credits: int,
    link_delay_cycles: int,
    data_service_cycles: int,
    cin: int,
    cout: int,
    send_cycles: tuple[int, ...],
    arrival_cycles: tuple[int, ...],
    output_intervals: tuple[tuple[int, int], ...],
    makespan: int,
) -> None:
    config = SimulationConfig(
        packet_sizes=packet_sizes,
        initial_credits=initial_credits,
        link_delay_cycles=link_delay_cycles,
        data_service_cycles=data_service_cycles,
        sender_middle_fifo_capacity=cin,
        middle_output_fifo_capacity=cout,
    )

    result = CreditSimulation(config).run()

    expected = expected_result(
        config,
        send_cycles=send_cycles,
        arrival_cycles=arrival_cycles,
        output_intervals=output_intervals,
        makespan=makespan,
    )
    assert result == expected
    assert_invariants(
        result,
        config,
        expect_exact_delay=(cin == -1 and cout == -1),
    )


def test_output_fifo_unbounded_only_removes_arrival_backpressure() -> None:
    config = SimulationConfig(
        packet_sizes=(1, 1, 1, 1),
        initial_credits=4,
        link_delay_cycles=0,
        data_service_cycles=5,
        sender_middle_fifo_capacity=-1,
        middle_output_fifo_capacity=-1,
    )

    result = CreditSimulation(config).run()

    assert [record.send_cycle for record in result.sends] == [0, 1, 2, 3]
    assert [record.arrival_cycle for record in result.arrivals] == [0, 1, 2, 3]
    assert [
        (record.start_cycle, record.end_cycle) for record in result.data_outputs
    ] == [(0, 5), (5, 10), (10, 15), (15, 20)]
    assert result.makespan == 20
    assert_invariants(result, config, expect_exact_delay=True)


def test_input_fifo_unbounded_removes_sender_backpressure() -> None:
    config = SimulationConfig(
        packet_sizes=(1, 1, 1, 1),
        initial_credits=4,
        link_delay_cycles=5,
        data_service_cycles=1,
        sender_middle_fifo_capacity=-1,
        middle_output_fifo_capacity=-1,
    )

    result = CreditSimulation(config).run()

    assert [record.send_cycle for record in result.sends] == [0, 1, 2, 3]
    assert [record.arrival_cycle for record in result.arrivals] == [5, 6, 7, 8]
    assert [
        (record.start_cycle, record.end_cycle) for record in result.data_outputs
    ] == [(5, 6), (6, 7), (7, 8), (8, 9)]
    assert result.makespan == 9
    assert_invariants(result, config, expect_exact_delay=True)


def test_default_capacities_match_the_typical_configuration() -> None:
    defaults = SimulationConfig(
        packet_sizes=(2, 3, 1),
        initial_credits=3,
        link_delay_cycles=2,
        data_service_cycles=2,
    )
    explicit = SimulationConfig(
        packet_sizes=(2, 3, 1),
        initial_credits=3,
        link_delay_cycles=2,
        data_service_cycles=2,
        sender_middle_fifo_capacity=-1,
        middle_output_fifo_capacity=2,
    )

    assert defaults.sender_middle_fifo_capacity == -1
    assert defaults.middle_output_fifo_capacity == 2
    assert CreditSimulation(defaults).run() == CreditSimulation(explicit).run()


def test_package_exports_the_documented_public_api() -> None:
    expected = {
        "CreditSimulation",
        "SimulationConfig",
        "SimulationResult",
        "Packet",
        "TimedPacket",
        "PacketSendRecord",
        "PacketArrivalRecord",
        "DataOutputRecord",
    }

    assert expected.issubset(set(credit_sim.__all__))
    assert all(hasattr(credit_sim, name) for name in expected)


def test_models_are_frozen_and_repeated_runs_are_independent() -> None:
    config = SimulationConfig((2, 3, 1), 3, 2, 2)
    simulation = CreditSimulation(config)

    first = simulation.run()
    second = simulation.run()

    assert first == second
    assert first is not second
    assert first.sends is not second.sends
    assert isinstance(first.sends, tuple)
    assert isinstance(first.arrivals, tuple)
    assert isinstance(first.data_outputs, tuple)
    with pytest.raises(FrozenInstanceError):
        setattr(first, "makespan", 0)
    with pytest.raises(FrozenInstanceError):
        setattr(config, "initial_credits", 99)


def test_credit_pool_wakes_a_waiting_acquire_in_the_release_cycle() -> None:
    env = simpy.Environment()
    credits = CreditPool(env, initial_credits=2)
    observations: dict[str, tuple[int, int]] = {}

    def requester():
        yield credits.acquire(1)
        observations["first_acquire"] = (int(env.now), credits.available)
        yield credits.acquire(2)
        observations["waiting_acquire"] = (int(env.now), credits.available)

    def releaser():
        yield env.timeout(3)
        observations["before_release"] = (int(env.now), credits.available)
        yield credits.release(1)
        observations["after_release"] = (int(env.now), credits.available)

    env.process(requester())
    env.process(releaser())
    env.run()

    assert observations["first_acquire"] == (0, 1)
    assert observations["before_release"] == (3, 1)
    assert observations["waiting_acquire"] == (3, 0)
    assert observations["after_release"] == (3, 0)
    assert credits.available == 0
    assert credits.credit_history == (1, 1, 1, 0)


def test_credit_pool_records_one_balance_per_cycle_and_keeps_snapshots() -> None:
    env = simpy.Environment()
    credits = CreditPool(env, initial_credits=4)
    snapshots: dict[str, tuple[int, ...]] = {}

    def exercise_pool():
        yield credits.acquire(2)
        yield credits.release(2)
        yield credits.acquire(3)
        snapshots["after_first_cycle"] = credits.credit_history
        yield env.timeout(3)
        yield credits.release(2)

    env.process(exercise_pool())
    env.run()

    assert snapshots["after_first_cycle"] == (1,)
    assert credits.credit_history == (1, 1, 1, 3)
    assert credits.available == 3


def test_recorder_builds_independent_immutable_snapshots() -> None:
    recorder = SimulationRecorder()
    recorder.record_send(packet_id=0, cycle=4)

    partial = recorder.build_result(initial_credits=2, final_credits=1, makespan=0)
    recorder.record_arrival(packet_id=0, cycle=5)
    recorder.record_data_output(
        packet_id=0,
        data_index=0,
        start_cycle=5,
        end_cycle=6,
    )
    complete = recorder.build_result(initial_credits=2, final_credits=2, makespan=6)

    assert partial.sends == (PacketSendRecord(packet_id=0, send_cycle=4),)
    assert partial.arrivals == ()
    assert partial.data_outputs == ()
    assert complete.arrivals == (PacketArrivalRecord(packet_id=0, arrival_cycle=5),)
    assert complete.data_outputs == (
        DataOutputRecord(
            packet_id=0,
            data_index=0,
            start_cycle=5,
            end_cycle=6,
        ),
    )
    assert recorder.build_result(2, 2, 6) == complete


def test_recorder_output_to_dict_keeps_all_records_and_order() -> None:
    result = run_config((2, 3, 1), 3, 2, 2, -1, 2)
    expected = {
        "initial_credits": 3,
        "final_credits": 3,
        "makespan": 16,
        "credit_history": [1, 1, 1, 1, 2, 2, 0, 0, 0, 0, 0, 0, 1, 1, 2, 2, 3],
        "precharge_refunds": [],
        "output_bandwidth": {
            "window_start_cycle": 2,
            "window_end_cycle": 16,
            "total_cycles": 14,
            "busy_cycle_count": 12,
            "idle_cycle_count": 2,
            "busy_cycles": [2, 3, 4, 5, 8, 9, 10, 11, 12, 13, 14, 15],
            "idle_cycles": [6, 7],
            "utilization": 12 / 14,
        },
        "sends": [
            {"packet_id": 0, "send_cycle": 0},
            {"packet_id": 1, "send_cycle": 6},
            {"packet_id": 2, "send_cycle": 10},
        ],
        "arrivals": [
            {"packet_id": 0, "arrival_cycle": 2},
            {"packet_id": 1, "arrival_cycle": 8},
            {"packet_id": 2, "arrival_cycle": 12},
        ],
        "data_outputs": [
            {
                "packet_id": 0,
                "data_index": 0,
                "start_cycle": 2,
                "end_cycle": 4,
            },
            {
                "packet_id": 0,
                "data_index": 1,
                "start_cycle": 4,
                "end_cycle": 6,
            },
            {
                "packet_id": 1,
                "data_index": 0,
                "start_cycle": 8,
                "end_cycle": 10,
            },
            {
                "packet_id": 1,
                "data_index": 1,
                "start_cycle": 10,
                "end_cycle": 12,
            },
            {
                "packet_id": 1,
                "data_index": 2,
                "start_cycle": 12,
                "end_cycle": 14,
            },
            {
                "packet_id": 2,
                "data_index": 0,
                "start_cycle": 14,
                "end_cycle": 16,
            },
        ],
    }

    assert result.to_dict() == expected

    first = result.to_dict()
    first["makespan"] = 0
    first["sends"].clear()
    assert result.to_dict() == expected


def test_result_to_json_is_readable_and_round_trips() -> None:
    result = run_config((1, 2), 2, 0, 1, -1, -1)

    encoded = result.to_json()

    assert encoded == json.dumps(result.to_dict(), ensure_ascii=False, indent=2)
    assert json.loads(encoded) == result.to_dict()
    assert "\n" in encoded
    assert result.to_json(indent=None) == json.dumps(
        result.to_dict(), ensure_ascii=False
    )
    assert "\n" not in result.to_json(indent=None)
    assert result.to_json() == CreditSimulation(
        SimulationConfig((1, 2), 2, 0, 1)
    ).run().to_json()


def test_result_save_json_writes_utf8_file_and_creates_parents(tmp_path) -> None:
    result = run_config((2, 3, 1), 3, 2, 2, -1, 2)
    destination = tmp_path / "reports" / "nested" / "result.json"

    returned_path = result.save_json(destination)

    assert returned_path == destination
    raw = destination.read_bytes()
    assert raw.decode("utf-8") == result.to_json() + "\n"
    assert b"\r\n" not in raw
    assert json.loads(raw) == result.to_dict()

    compact = tmp_path / "compact.json"
    result.save_json(compact, indent=None)
    assert compact.read_text(encoding="utf-8") == result.to_json(indent=None) + "\n"


def test_middle_layer_paces_same_due_entries_one_per_cycle() -> None:
    env = simpy.Environment()
    incoming = simpy.Store(env, capacity=2)
    outgoing = simpy.Store(env, capacity=float("inf"))
    recorder = SimulationRecorder()
    middle = MiddleLayer(
        env=env,
        delay_cycles=0,
        sender_middle_fifo=incoming,
        middle_output_fifo=outgoing,
        recorder=recorder,
    )

    def inject_two_entries_with_the_same_due_cycle():
        yield incoming.put(TimedPacket(Packet(packet_id=0, data_count=1), 0))
        yield incoming.put(TimedPacket(Packet(packet_id=1, data_count=1), 0))

    middle.start()
    env.process(inject_two_entries_with_the_same_due_cycle())
    env.run()

    result = recorder.build_result(
        initial_credits=0,
        final_credits=0,
        makespan=int(env.now),
    )
    assert result.arrivals == (
        PacketArrivalRecord(packet_id=0, arrival_cycle=0),
        PacketArrivalRecord(packet_id=1, arrival_cycle=1),
    )
    assert [packet.packet_id for packet in outgoing.items] == [0, 1]
    assert int(env.now) == 1


def test_middle_layer_forks_delay_and_refund_paths() -> None:
    env = simpy.Environment()
    incoming = simpy.Store(env, capacity=float("inf"))
    outgoing = simpy.Store(env, capacity=float("inf"))
    recorder = SimulationRecorder()
    credits = CreditPool(env, initial_credits=12)
    middle = MiddleLayer(
        env=env,
        delay_cycles=200,
        sender_middle_fifo=incoming,
        middle_output_fifo=outgoing,
        recorder=recorder,
        credits=credits,
        precharge_credits=4,
        precharge_refund_delay_cycles=30,
    )

    def reserve_for_three_packets():
        for _ in range(3):
            yield credits.acquire(4)

    def inject_three_packets():
        yield env.timeout(20)
        for offset in range(3):
            if offset:
                yield env.timeout(1)
            yield incoming.put(
                TimedPacket(
                    packet=Packet(packet_id=offset, data_count=1),
                    send_cycle=20 + offset,
                )
            )

    middle.start()
    env.process(reserve_for_three_packets())
    env.process(inject_three_packets())
    env.run()

    result = recorder.build_result(
        initial_credits=12,
        final_credits=credits.available,
        makespan=int(env.now),
        credit_history=credits.credit_history,
    )
    assert result.sends == ()
    assert [record.packet_id for record in result.arrivals] == [0, 1, 2]
    assert [record.arrival_cycle for record in result.arrivals] == [220, 221, 222]
    assert result.precharge_refunds == (
        PrechargeRefundRecord(packet_id=0, refund_cycle=50, amount=3),
        PrechargeRefundRecord(packet_id=1, refund_cycle=51, amount=3),
        PrechargeRefundRecord(packet_id=2, refund_cycle=52, amount=3),
    )
    # Only the three over-reserved credits per packet have been returned;
    # one genuine credit per Data is still reserved because no output ran.
    assert result.final_credits == 9


def random_configs(*, seed: int, count: int) -> Iterator[SimulationConfig]:
    rng = random.Random(seed)
    for _ in range(count):
        packet_count = rng.randint(1, 6)
        packet_sizes = tuple(rng.randint(1, 4) for _ in range(packet_count))
        largest_packet = max(packet_sizes)
        yield SimulationConfig(
            packet_sizes=packet_sizes,
            initial_credits=rng.randint(largest_packet, largest_packet + 6),
            link_delay_cycles=rng.randint(0, 3),
            data_service_cycles=rng.randint(1, 3),
            sender_middle_fifo_capacity=rng.choice((-1, 1, 2, 3)),
            middle_output_fifo_capacity=rng.choice((-1, 1, 2, 3)),
        )


def test_random_valid_configurations_satisfy_all_invariants() -> None:
    for config in random_configs(seed=20261219, count=1200):
        result = CreditSimulation(config).run()
        assert_invariants(
            result,
            config,
            expect_exact_delay=(
                config.sender_middle_fifo_capacity == -1
                and config.middle_output_fifo_capacity == -1
            ),
        )
