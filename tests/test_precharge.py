"""Tests for Sender Credit precharge and MiddleLayer delayed refunds."""

from __future__ import annotations

import json
import random

import pytest
import simpy

from credit_sim import (
    CreditSimulation,
    DataOutputRecord,
    PacketArrivalRecord,
    PacketSendRecord,
    PrechargeRefundRecord,
    SimulationConfig,
    run_equal_packet_simulation,
)
from credit_sim.cli import main
from credit_sim.credit import CreditPool
from credit_sim.entities import Packet
from credit_sim.sender import Sender
from credit_sim.simulation import SimulationRecorder


def run(**overrides) -> CreditSimulation:
    values = {
        "packet_sizes": (1,),
        "initial_credits": 2,
        "link_delay_cycles": 3,
        "data_service_cycles": 1,
        "sender_precharge_credits": 2,
        "precharge_refund_delay_cycles": 1,
    }
    values.update(overrides)
    return CreditSimulation(SimulationConfig(**values))


def test_precharge_defaults_preserve_the_existing_model() -> None:
    config = SimulationConfig((2, 3, 1), 3, 2, 2)

    assert config.sender_precharge_credits is None
    assert config.precharge_refund_delay_cycles == 0

    baseline = CreditSimulation(config).run()
    same_reservation = CreditSimulation(
        SimulationConfig(
            (1, 1),
            1,
            2,
            1,
            sender_precharge_credits=1,
            precharge_refund_delay_cycles=1,
        )
    ).run()
    no_precharge = CreditSimulation(
        SimulationConfig((1, 1), 1, 2, 1)
    ).run()

    assert baseline.precharge_refunds == ()
    assert same_reservation == no_precharge
    assert same_reservation.precharge_refunds == ()


def test_precharge_deducts_reserved_then_refunds_excess_in_one_operation() -> None:
    result = run().run()

    assert result.sends == (PacketSendRecord(packet_id=0, send_cycle=0),)
    assert result.arrivals == (
        PacketArrivalRecord(packet_id=0, arrival_cycle=3),
    )
    assert result.data_outputs == (
        DataOutputRecord(
            packet_id=0,
            data_index=0,
            start_cycle=3,
            end_cycle=4,
        ),
    )
    # 初始 2 个 Credit 在 t=0 全部预扣；t=1 一次返还 2 - 1 = 1。
    assert result.precharge_refunds == (
        PrechargeRefundRecord(packet_id=0, refund_cycle=1, amount=1),
    )
    assert result.credit_history == (0, 1, 1, 1, 2)
    assert result.final_credits == 2

    payload = result.to_dict()
    assert payload["precharge_refunds"] == [
        {"packet_id": 0, "refund_cycle": 1, "amount": 1}
    ]
    assert json.loads(result.to_json()) == payload


def test_sender_waits_until_full_reserved_amount_is_available() -> None:
    result = run(
        packet_sizes=(1, 1),
        initial_credits=2,
        link_delay_cycles=2,
    ).run()

    # t=1 的返还只让余额到 1，仍不足预扣 2；必须等到 t=3 返还真实 Credit。
    assert [record.send_cycle for record in result.sends] == [0, 3]
    assert [record.arrival_cycle for record in result.arrivals] == [2, 5]
    assert result.precharge_refunds == (
        PrechargeRefundRecord(packet_id=0, refund_cycle=1, amount=1),
        PrechargeRefundRecord(packet_id=1, refund_cycle=4, amount=1),
    )
    assert result.credit_history == (0, 1, 1, 0, 1, 1, 2)
    assert result.final_credits == 2


def test_sender_only_reserves_and_does_not_start_refunds() -> None:
    env = simpy.Environment()
    recorder = SimulationRecorder()
    credits = CreditPool(env, 2)
    fifo = simpy.Store(env, capacity=1)
    sender = Sender(
        env,
        (Packet(packet_id=0, data_count=1),),
        credits,
        fifo,
        recorder,
        precharge_credits=2,
    )
    sender.start()
    env.run()
    result = recorder.build_result(
        initial_credits=2,
        final_credits=credits.available,
        makespan=int(env.now),
        credit_history=credits.credit_history,
    )

    assert result.sends == (PacketSendRecord(packet_id=0, send_cycle=0),)
    assert result.precharge_refunds == ()
    assert result.final_credits == 0
    assert result.credit_history == (0,)


def test_refunds_follow_independent_timers_while_packets_are_in_flight() -> None:
    """The second and third refunds must not wait for the first packet's delay."""
    result = run(
        packet_sizes=(1, 1, 1),
        initial_credits=4,
        link_delay_cycles=5,
        sender_precharge_credits=2,
        precharge_refund_delay_cycles=2,
    ).run()

    assert [record.send_cycle for record in result.sends] == [0, 1, 3]
    assert [record.arrival_cycle for record in result.arrivals] == [5, 6, 8]
    assert result.precharge_refunds == (
        PrechargeRefundRecord(packet_id=0, refund_cycle=2, amount=1),
        PrechargeRefundRecord(packet_id=1, refund_cycle=3, amount=1),
        PrechargeRefundRecord(packet_id=2, refund_cycle=5, amount=1),
    )
    assert result.credit_history == (2, 0, 1, 0, 0, 1, 2, 3, 3, 4)
    assert result.final_credits == 4
    assert result.makespan == 9


def test_refund_timer_is_independent_of_long_delay_and_later_packets() -> None:
    result = run(
        packet_sizes=(1, 1, 1),
        initial_credits=12,
        link_delay_cycles=200,
        data_service_cycles=1,
        sender_precharge_credits=4,
        precharge_refund_delay_cycles=50,
    ).run()

    assert [record.send_cycle for record in result.sends] == [0, 1, 2]
    assert [record.arrival_cycle for record in result.arrivals] == [200, 201, 202]
    assert result.precharge_refunds == (
        PrechargeRefundRecord(packet_id=0, refund_cycle=50, amount=3),
        PrechargeRefundRecord(packet_id=1, refund_cycle=51, amount=3),
        PrechargeRefundRecord(packet_id=2, refund_cycle=52, amount=3),
    )
    assert result.credit_history[49:53] == (0, 3, 6, 9)
    assert result.final_credits == 12


def test_refund_may_happen_in_the_send_cycle_or_at_full_link_delay() -> None:
    immediate = run(
        packet_sizes=(2,),
        initial_credits=3,
        link_delay_cycles=2,
        sender_precharge_credits=3,
        precharge_refund_delay_cycles=0,
    ).run()
    at_link_delay = run(
        packet_sizes=(1,),
        initial_credits=2,
        link_delay_cycles=2,
        data_service_cycles=2,
        precharge_refund_delay_cycles=2,
    ).run()

    assert immediate.precharge_refunds == (
        PrechargeRefundRecord(packet_id=0, refund_cycle=0, amount=1),
    )
    assert immediate.credit_history == (1, 1, 1, 2, 3)
    assert at_link_delay.precharge_refunds == (
        PrechargeRefundRecord(packet_id=0, refund_cycle=2, amount=1),
    )
    assert at_link_delay.arrivals[0].arrival_cycle == 2
    assert at_link_delay.credit_history == (0, 0, 1, 1, 2)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"precharge_refund_delay_cycles": 1, "sender_precharge_credits": None},
         "requires sender_precharge_credits"),
        ({"sender_precharge_credits": 0}, "sender_precharge_credits"),
        ({"sender_precharge_credits": True}, "sender_precharge_credits"),
        ({"precharge_refund_delay_cycles": -1}, "precharge_refund_delay_cycles"),
        ({"precharge_refund_delay_cycles": 4, "link_delay_cycles": 3},
         "less than or equal to link_delay_cycles"),
        ({"packet_sizes": (2, 3), "initial_credits": 5,
          "sender_precharge_credits": 2},
         "every packet's data_count"),
    ],
)
def test_invalid_precharge_configuration_is_rejected(overrides, message) -> None:
    with pytest.raises(ValueError, match=message):
        run(**overrides).run()


def test_random_precharge_configurations_conserve_and_record_credits() -> None:
    rng = random.Random(20261220)
    for _ in range(300):
        packet_sizes = tuple(rng.randint(1, 4) for _ in range(rng.randint(1, 5)))
        precharge = rng.randint(max(packet_sizes), max(packet_sizes) + 3)
        link_delay = rng.randint(0, 5)
        config = SimulationConfig(
            packet_sizes=packet_sizes,
            initial_credits=rng.randint(precharge, precharge + 5),
            link_delay_cycles=link_delay,
            data_service_cycles=rng.randint(1, 3),
            sender_middle_fifo_capacity=rng.choice((-1, 1, 2, 3)),
            middle_output_fifo_capacity=rng.choice((-1, 1, 2, 3)),
            sender_precharge_credits=precharge,
            precharge_refund_delay_cycles=rng.randint(0, link_delay),
        )
        result = CreditSimulation(config).run()

        assert len(result.sends) == len(packet_sizes)
        assert len(result.arrivals) == len(packet_sizes)
        assert len(result.data_outputs) == sum(packet_sizes)
        assert result.final_credits == config.initial_credits
        assert result.makespan == max(
            record.end_cycle for record in result.data_outputs
        )

        arrivals = {record.packet_id: record.arrival_cycle for record in result.arrivals}
        expected_refund_packet_ids = [
            send.packet_id
            for send in result.sends
            if precharge > packet_sizes[send.packet_id]
        ]
        assert [refund.packet_id for refund in result.precharge_refunds] == (
            expected_refund_packet_ids
        )
        for send, refund in zip(
            (send for send in result.sends if precharge > packet_sizes[send.packet_id]),
            result.precharge_refunds,
            strict=True,
        ):
            assert refund.amount == precharge - packet_sizes[send.packet_id]
            assert refund.refund_cycle == (
                send.send_cycle + config.precharge_refund_delay_cycles
            )
            assert refund.refund_cycle <= arrivals[send.packet_id]

        sends_by_cycle: dict[int, list[int]] = {}
        for send in result.sends:
            sends_by_cycle.setdefault(send.send_cycle, []).append(send.packet_id)
        refunds_by_cycle: dict[int, int] = {}
        for refund in result.precharge_refunds:
            refunds_by_cycle[refund.refund_cycle] = (
                refunds_by_cycle.get(refund.refund_cycle, 0) + refund.amount
            )
        refunded_packets_by_cycle: dict[int, set[int]] = {}
        for refund in result.precharge_refunds:
            refunded_packets_by_cycle.setdefault(refund.refund_cycle, set()).add(
                refund.packet_id
            )
        completions_by_cycle: dict[int, int] = {}
        for output in result.data_outputs:
            completions_by_cycle[output.end_cycle] = (
                completions_by_cycle.get(output.end_cycle, 0) + 1
            )

        balance = config.initial_credits
        sent_data_count = 0
        completed_data_count = 0
        for cycle in range(result.makespan + 1):
            completed_now = completions_by_cycle.get(cycle, 0)
            balance += completed_now
            completed_data_count += completed_now
            balance += refunds_by_cycle.get(cycle, 0)
            refunded_packet_ids = {
                packet_id
                for refund_cycle in range(cycle + 1)
                for packet_id in refunded_packets_by_cycle.get(refund_cycle, set())
            }
            for packet_id in sends_by_cycle.get(cycle, []):
                assert balance >= precharge
                balance -= precharge
                sent_data_count += packet_sizes[packet_id]

            unrefunded_excess = sum(
                precharge - packet_sizes[send.packet_id]
                for send in result.sends
                if send.send_cycle <= cycle
                and send.packet_id not in refunded_packet_ids
            )
            in_flight_data = sent_data_count - completed_data_count
            assert 0 <= balance <= config.initial_credits
            assert (
                balance + in_flight_data + unrefunded_excess
                == config.initial_credits
            )
            assert balance == result.credit_history[cycle]


def test_equal_packet_helper_and_cli_expose_precharge_settings(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    result = run_equal_packet_simulation(
        credits=2,
        packet_count=1,
        data_service_cycles=1,
        data_per_packet=1,
        link_delay_cycles=3,
        sender_precharge_credits=2,
        precharge_refund_delay_cycles=1,
        json_path="out/result.json",
    )

    assert result == run().run()
    exported = tmp_path / "out" / "result.json"
    assert json.loads(exported.read_text(encoding="utf-8")) == result.to_dict()

    exit_code = main(
        [
            "--credits",
            "2",
            "--packet-count",
            "1",
            "--data-service-cycles",
            "1",
            "--data-per-packet",
            "1",
            "--link-delay-cycles",
            "3",
            "--sender-precharge-credits",
            "2",
            "--precharge-refund-delay-cycles",
            "1",
            "--json",
            str(tmp_path / "cli" / "result.json"),
        ]
    )

    assert exit_code == 0
    assert "带宽利用率：" in capsys.readouterr().out
    assert json.loads((tmp_path / "cli" / "result.json").read_text("utf-8")) == (
        result.to_dict()
    )


def test_cli_rejects_refund_delay_beyond_middle_delay(capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(
            [
                "--credits",
                "2",
                "--packet-count",
                "1",
                "--data-service-cycles",
                "1",
                "--data-per-packet",
                "1",
                "--link-delay-cycles",
                "2",
                "--sender-precharge-credits",
                "2",
                "--precharge-refund-delay-cycles",
                "3",
            ]
        )

    assert exc_info.value.code == 2
    assert "precharge_refund_delay_cycles" in capsys.readouterr().err
