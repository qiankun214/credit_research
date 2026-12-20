"""Tests for the additive delay → expansion → delay Credit model."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import FrozenInstanceError
import json
import random

import pytest

from credit_sim.entities import (
    DataOutputRecord,
    PacketSendRecord,
    PrechargeRefundRecord,
)
from credit_sim.refined import (
    DataArrivalRecord,
    PacketFirstDelayArrivalRecord,
    RefinedCreditSimulation,
    RefinedSimulationConfig,
    RefundMode,
)


FIRST = RefundMode.FIRST_DELAY
EXIT = RefundMode.EXPANSION_EXIT


@pytest.mark.parametrize(
    ("mode", "expected_refunds"),
    [
        (
            FIRST,
            tuple(
                PrechargeRefundRecord(packet_id=i, refund_cycle=i + 1, amount=2)
                for i in range(4)
            ),
        ),
        (
            EXIT,
            tuple(
                PrechargeRefundRecord(packet_id=i, refund_cycle=i + 3, amount=2)
                for i in range(4)
            ),
        ),
    ],
)
def test_excess_refund_mode_changes_only_excess_timing(
    mode: RefundMode,
    expected_refunds: tuple[PrechargeRefundRecord, ...],
) -> None:
    config = RefinedSimulationConfig(
        packet_sizes=(1, 1, 1, 1),
        initial_credits=12,
        first_delay_cycles=2,
        second_delay_cycles=5,
        data_service_cycles=1,
        sender_precharge_credits=3,
        precharge_refund_delay_cycles=1,
        refund_mode=mode,
    )

    result = RefinedCreditSimulation(config).run()

    assert result.sends == tuple(
        PacketSendRecord(packet_id=i, send_cycle=i) for i in range(4)
    )
    assert result.first_delay_arrivals == tuple(
        PacketFirstDelayArrivalRecord(packet_id=i, arrival_cycle=i + 2)
        for i in range(4)
    )
    assert result.data_outputs == tuple(
        DataOutputRecord(
            packet_id=i,
            data_index=0,
            start_cycle=i + 2,
            end_cycle=i + 3,
        )
        for i in range(4)
    )
    # Genuine Credits always follow the second delay, in both modes.
    assert result.data_arrivals == tuple(
        DataArrivalRecord(
            packet_id=i,
            data_index=0,
            arrival_cycle=i + 8,
        )
        for i in range(4)
    )
    assert result.precharge_refunds == expected_refunds
    assert result.final_credits == 12
    assert result.makespan == 11
    assert result.refund_mode is mode


@pytest.mark.parametrize(
    ("mode", "expected_refund_cycles"),
    [
        (FIRST, (0, 8)),
        (EXIT, (3, 11)),
    ],
)
def test_genuine_credit_waits_for_second_delay_and_unlocks_sender(
    mode: RefundMode, expected_refund_cycles: tuple[int, int]
) -> None:
    config = RefinedSimulationConfig(
        packet_sizes=(1, 1),
        initial_credits=3,
        first_delay_cycles=2,
        second_delay_cycles=5,
        data_service_cycles=1,
        sender_precharge_credits=3,
        precharge_refund_delay_cycles=0,
        refund_mode=mode,
    )

    result = RefinedCreditSimulation(config).run()

    # Packet 0 is sent at 0. Its expansion output is at 3, but its genuine
    # Credit only arrives at 8. The excess refund alone leaves only 2 credits,
    # so Packet 1 cannot be sent at 3; it waits for the genuine Credit at 8.
    assert tuple(record.send_cycle for record in result.sends) == (0, 8)
    assert tuple(record.arrival_cycle for record in result.data_arrivals) == (
        8,
        16,
    )
    assert tuple(
        record.refund_cycle for record in result.precharge_refunds
    ) == expected_refund_cycles
    assert tuple(record.amount for record in result.precharge_refunds) == (2, 2)
    # At cycle 7 the excess is already back in both modes, but no genuine
    # one-per-Data Credit has returned yet.
    assert result.credit_history[7] == 2
    assert result.final_credits == 3
    assert result.makespan == 16


def test_expansion_exit_refunds_once_when_last_data_of_packet_completes() -> None:
    config = RefinedSimulationConfig(
        packet_sizes=(3,),
        initial_credits=5,
        first_delay_cycles=2,
        second_delay_cycles=4,
        data_service_cycles=2,
        sender_precharge_credits=5,
        precharge_refund_delay_cycles=0,
        refund_mode=EXIT,
    )

    result = RefinedCreditSimulation(config).run()

    assert result.sends == (PacketSendRecord(packet_id=0, send_cycle=0),)
    assert tuple(
        (record.start_cycle, record.end_cycle) for record in result.data_outputs
    ) == ((2, 4), (4, 6), (6, 8))
    # One complete refund of the two excess Credits, only at the last Data's
    # expansion output completion (cycle 8), not one credit at a time.
    assert result.precharge_refunds == (
        PrechargeRefundRecord(packet_id=0, refund_cycle=8, amount=2),
    )
    # Each genuine Credit is after its own expansion completion + delay 4.
    assert tuple(
        (record.data_index, record.arrival_cycle)
        for record in result.data_arrivals
    ) == ((0, 8), (1, 10), (2, 12))
    assert result.final_credits == 5
    assert result.makespan == 12


def test_first_delay_refund_uses_configured_delay_not_packet_delay() -> None:
    config = RefinedSimulationConfig(
        packet_sizes=(1,),
        initial_credits=3,
        first_delay_cycles=5,
        second_delay_cycles=2,
        data_service_cycles=1,
        sender_precharge_credits=3,
        precharge_refund_delay_cycles=2,
        refund_mode=FIRST,
    )

    result = RefinedCreditSimulation(config).run()

    assert result.first_delay_arrivals[0].arrival_cycle == 5
    assert result.data_outputs[0].start_cycle == 5
    assert result.precharge_refunds == (
        PrechargeRefundRecord(packet_id=0, refund_cycle=2, amount=2),
    )
    assert result.data_arrivals[0].arrival_cycle == 8
    assert result.makespan == 8


def test_without_precharge_only_genuine_credits_return_after_second_delay() -> None:
    config = RefinedSimulationConfig(
        packet_sizes=(2,),
        initial_credits=2,
        first_delay_cycles=1,
        second_delay_cycles=3,
        data_service_cycles=2,
    )

    result = RefinedCreditSimulation(config).run()

    assert result.precharge_refunds == ()
    assert tuple(
        (record.start_cycle, record.end_cycle) for record in result.data_outputs
    ) == ((1, 3), (3, 5))
    assert tuple(
        (record.data_index, record.arrival_cycle)
        for record in result.data_arrivals
    ) == ((0, 6), (1, 8))
    assert result.credit_history == (0, 0, 0, 0, 0, 0, 1, 1, 2)
    assert result.final_credits == 2
    assert result.makespan == 8


@pytest.mark.parametrize(
    (
        "first_delay",
        "second_delay",
        "expected_first_arrivals",
        "expected_outputs",
        "expected_final_arrivals",
        "expected_makespan",
    ),
    [
        (
            0,
            3,
            (0, 1),
            ((0, 2), (2, 4)),
            (5, 7),
            7,
        ),
        (
            4,
            0,
            (4, 5),
            ((4, 6), (6, 8)),
            (6, 8),
            8,
        ),
    ],
)
def test_both_delay_stages_are_configured_independently(
    first_delay: int,
    second_delay: int,
    expected_first_arrivals: tuple[int, int],
    expected_outputs: tuple[tuple[int, int], tuple[int, int]],
    expected_final_arrivals: tuple[int, int],
    expected_makespan: int,
) -> None:
    config = RefinedSimulationConfig(
        packet_sizes=(1, 1),
        initial_credits=2,
        first_delay_cycles=first_delay,
        second_delay_cycles=second_delay,
        data_service_cycles=2,
    )

    result = RefinedCreditSimulation(config).run()

    assert tuple(
        record.arrival_cycle for record in result.first_delay_arrivals
    ) == expected_first_arrivals
    assert tuple(
        (record.start_cycle, record.end_cycle) for record in result.data_outputs
    ) == expected_outputs
    assert tuple(
        record.arrival_cycle for record in result.data_arrivals
    ) == expected_final_arrivals
    assert result.makespan == expected_makespan


def test_expansion_exit_mode_ignores_first_delay_refund_delay() -> None:
    config = RefinedSimulationConfig(
        packet_sizes=(1,),
        initial_credits=4,
        first_delay_cycles=1,
        second_delay_cycles=1,
        data_service_cycles=1,
        sender_precharge_credits=4,
        # This value would be rejected in FIRST_DELAY mode, but the mode below
        # never reads it.
        precharge_refund_delay_cycles=99,
        refund_mode=EXIT,
    )

    result = RefinedCreditSimulation(config).run()

    assert result.precharge_refunds == (
        PrechargeRefundRecord(packet_id=0, refund_cycle=2, amount=3),
    )
    assert result.data_arrivals[0].arrival_cycle == 3


def test_result_json_round_trip_and_save(tmp_path) -> None:
    config = RefinedSimulationConfig(
        packet_sizes=(2, 1),
        initial_credits=4,
        first_delay_cycles=0,
        second_delay_cycles=2,
        data_service_cycles=1,
        sender_precharge_credits=3,
        refund_mode=EXIT,
    )
    result = RefinedCreditSimulation(config).run()

    payload = result.to_dict()
    assert payload["refund_mode"] == "expansion_exit"
    assert payload["sends"] == [
        {"packet_id": 0, "send_cycle": 0},
        {"packet_id": 1, "send_cycle": 3},
    ]
    assert payload["data_arrivals"] == [
        {"packet_id": 0, "data_index": 0, "arrival_cycle": 3},
        {"packet_id": 0, "data_index": 1, "arrival_cycle": 4},
        {"packet_id": 1, "data_index": 0, "arrival_cycle": 6},
    ]
    assert json.loads(result.to_json()) == payload
    assert json.loads(result.to_json(indent=None)) == payload

    destination = result.save_json(tmp_path / "nested" / "refined.json")
    assert destination.read_text(encoding="utf-8") == result.to_json() + "\n"
    assert json.loads(destination.read_text(encoding="utf-8")) == payload


def test_configuration_and_result_are_frozen() -> None:
    config = RefinedSimulationConfig((1,), 1, 0, 0, 1)
    result = RefinedCreditSimulation(config).run()
    with pytest.raises(FrozenInstanceError):
        config.first_delay_cycles = 2  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        result.makespan = 2  # type: ignore[misc]


@pytest.mark.parametrize(
    ("config", "message"),
    [
        (RefinedSimulationConfig((), 1, 0, 0, 1), "packet_sizes"),
        (RefinedSimulationConfig((1,), 1, -1, 0, 1), "first_delay_cycles"),
        (RefinedSimulationConfig((1,), 1, 0, -1, 1), "second_delay_cycles"),
        (RefinedSimulationConfig((1,), 1, 0, 0, 0), "data_service_cycles"),
        (RefinedSimulationConfig((2,), 1, 0, 0, 1), "initial_credits"),
        (
            RefinedSimulationConfig(
                (1,), 1, 0, 0, 1, precharge_refund_delay_cycles=1
            ),
            "requires sender_precharge_credits",
        ),
        (
            RefinedSimulationConfig(
                (2,), 2, 0, 0, 1, sender_precharge_credits=1
            ),
            "sender_precharge_credits",
        ),
        (
            RefinedSimulationConfig(
                (1,),
                3,
                2,
                0,
                1,
                sender_precharge_credits=3,
                precharge_refund_delay_cycles=3,
                refund_mode=FIRST,
            ),
            "first_delay_cycles",
        ),
        (
            RefinedSimulationConfig(
                (1,), 2, 0, 0, 1, sender_precharge_credits=2, refund_mode="bad"
            ),
            "refund_mode",
        ),
    ],
)
def test_invalid_configurations_are_rejected(
    config: RefinedSimulationConfig, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        RefinedCreditSimulation(config).run()


def _random_config(rng: random.Random) -> RefinedSimulationConfig:
    packet_sizes = tuple(rng.randint(1, 4) for _ in range(rng.randint(1, 6)))
    largest = max(packet_sizes)
    first_delay = rng.randint(0, 4)
    second_delay = rng.randint(0, 5)
    service = rng.randint(1, 3)

    if rng.choice((False, True)):
        return RefinedSimulationConfig(
            packet_sizes=packet_sizes,
            initial_credits=rng.randint(largest, largest + 5),
            first_delay_cycles=first_delay,
            second_delay_cycles=second_delay,
            data_service_cycles=service,
        )

    precharge = largest + rng.randint(0, 3)
    mode = rng.choice((FIRST, EXIT))
    refund_delay = (
        rng.randint(0, first_delay)
        if mode is FIRST
        else rng.randint(0, 10)  # ignored in EXIT mode
    )
    return RefinedSimulationConfig(
        packet_sizes=packet_sizes,
        initial_credits=rng.randint(precharge, precharge + 6),
        first_delay_cycles=first_delay,
        second_delay_cycles=second_delay,
        data_service_cycles=service,
        sender_precharge_credits=precharge,
        precharge_refund_delay_cycles=refund_delay,
        refund_mode=mode,
    )


def test_random_refined_configurations_match_independent_expected_timeline() -> None:
    rng = random.Random(20261220)
    for _ in range(300):
        config = _random_config(rng)
        mode = RefundMode(config.refund_mode)
        result = RefinedCreditSimulation(config).run()
        sizes = config.packet_sizes
        precharge = config.sender_precharge_credits
        reservation = precharge if precharge is not None else None

        assert [record.packet_id for record in result.sends] == list(
            range(len(sizes))
        )
        send_cycles = tuple(record.send_cycle for record in result.sends)
        assert all(
            later >= earlier + 1
            for earlier, later in zip(send_cycles, send_cycles[1:])
        )
        assert result.refund_mode is mode

        # Stage 1: each Packet arrives exactly first_delay after its send.
        expected_first = tuple(
            send + config.first_delay_cycles for send in send_cycles
        )
        assert tuple(
            record.arrival_cycle for record in result.first_delay_arrivals
        ) == expected_first

        # Expansion: one serial server, S cycles per Data, FIFO packet order.
        expected_outputs: list[tuple[int, int, int, int]] = []
        cursor = 0
        packet_expansion_end: dict[int, int] = {}
        for packet_id, count in enumerate(sizes):
            start = max(cursor, expected_first[packet_id])
            for data_index in range(count):
                end = start + config.data_service_cycles
                expected_outputs.append((packet_id, data_index, start, end))
                cursor = end
                start = end
            packet_expansion_end[packet_id] = cursor
        assert [
            (r.packet_id, r.data_index, r.start_cycle, r.end_cycle)
            for r in result.data_outputs
        ] == expected_outputs

        # Stage 2: independent fixed delay per Data, then one genuine Credit.
        expected_arrivals = [
            (packet_id, data_index, end + config.second_delay_cycles)
            for packet_id, data_index, _start, end in expected_outputs
        ]
        assert [
            (r.packet_id, r.data_index, r.arrival_cycle)
            for r in result.data_arrivals
        ] == expected_arrivals

        # Excess refunds: either at send + configured refund delay, or once
        # when the Packet's last Data finishes Expansion.
        expected_refunds: list[tuple[int, int, int]] = []
        if precharge is not None:
            for packet_id, count in enumerate(sizes):
                excess = precharge - count
                if excess <= 0:
                    continue
                refund_cycle = (
                    send_cycles[packet_id] + config.precharge_refund_delay_cycles
                    if mode is FIRST
                    else packet_expansion_end[packet_id]
                )
                expected_refunds.append((packet_id, refund_cycle, excess))
        assert [
            (r.packet_id, r.refund_cycle, r.amount)
            for r in result.precharge_refunds
        ] == expected_refunds

        # End-of-cycle Credit history follows from the recorded operations.
        assert len(result.credit_history) == result.makespan + 1
        balance = config.initial_credits
        by_cycle_sends: dict[int, list[int]] = defaultdict(list)
        by_cycle_arrivals: dict[int, int] = defaultdict(int)
        by_cycle_refunds: dict[int, int] = defaultdict(int)
        for packet_id, cycle in enumerate(send_cycles):
            by_cycle_sends[cycle].append(packet_id)
        for _packet_id, _data_index, cycle in expected_arrivals:
            by_cycle_arrivals[cycle] += 1
        for _packet_id, cycle, amount in expected_refunds:
            by_cycle_refunds[cycle] += amount

        expected_history = []
        for cycle in range(result.makespan + 1):
            for packet_id in by_cycle_sends[cycle]:
                charged = (
                    sizes[packet_id]
                    if reservation is None
                    else reservation
                )
                balance -= charged
            balance += by_cycle_arrivals[cycle]
            balance += by_cycle_refunds[cycle]
            expected_history.append(balance)
        assert result.credit_history == tuple(expected_history)
        assert result.final_credits == config.initial_credits
        assert result.makespan == expected_arrivals[-1][2]
        assert result.output_bandwidth.busy_cycle_count == (
            len(expected_outputs) * config.data_service_cycles
        )
