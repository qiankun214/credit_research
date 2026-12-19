"""Tests for output-channel bandwidth monitoring."""

from __future__ import annotations

import json
import random

import pytest

from credit_sim import (
    CreditSimulation,
    DataOutputRecord,
    OutputBandwidthReport,
    SimulationConfig,
    SimulationResult,
)


EXAMPLE_CONFIG = SimulationConfig(
    packet_sizes=(2, 3, 1),
    initial_credits=3,
    link_delay_cycles=2,
    data_service_cycles=2,
    sender_middle_fifo_capacity=-1,
    middle_output_fifo_capacity=2,
)


def test_example_reports_busy_and_idle_cycles_between_first_and_last_data() -> None:
    result = CreditSimulation(EXAMPLE_CONFIG).run()

    report = result.output_bandwidth

    assert report == OutputBandwidthReport(
        window_start_cycle=2,
        window_end_cycle=16,
        total_cycles=14,
        busy_cycles=(2, 3, 4, 5, 8, 9, 10, 11, 12, 13, 14, 15),
        idle_cycles=(6, 7),
        utilization=12 / 14,
    )
    assert report.busy_cycle_count == 12
    assert report.idle_cycle_count == 2
    assert report.utilization == pytest.approx(6 / 7)
    assert report.window_start_cycle == result.data_outputs[0].start_cycle
    assert report.window_end_cycle == result.data_outputs[-1].end_cycle


def test_single_data_occupies_every_cycle_in_its_service_interval() -> None:
    config = SimulationConfig(
        packet_sizes=(1,),
        initial_credits=1,
        link_delay_cycles=0,
        data_service_cycles=3,
        sender_middle_fifo_capacity=-1,
        middle_output_fifo_capacity=-1,
    )
    result = CreditSimulation(config).run()

    report = result.output_bandwidth

    assert result.data_outputs == (
        DataOutputRecord(packet_id=0, data_index=0, start_cycle=0, end_cycle=3),
    )
    assert report.window_start_cycle == 0
    assert report.window_end_cycle == 3
    assert report.busy_cycles == (0, 1, 2)
    assert report.idle_cycles == ()
    assert report.total_cycles == 3
    assert report.utilization == 1.0


def test_no_recorded_data_has_an_empty_report() -> None:
    result = SimulationResult(
        sends=(),
        arrivals=(),
        data_outputs=(),
        initial_credits=0,
        final_credits=0,
        makespan=0,
    )

    report = result.output_bandwidth

    assert report == OutputBandwidthReport(None, None, 0, (), (), 0.0)
    assert report.busy_cycle_count == 0
    assert report.idle_cycle_count == 0
    assert report.to_dict() == {
        "window_start_cycle": None,
        "window_end_cycle": None,
        "total_cycles": 0,
        "busy_cycle_count": 0,
        "idle_cycle_count": 0,
        "busy_cycles": [],
        "idle_cycles": [],
        "utilization": 0.0,
    }
    assert result.to_dict()["output_bandwidth"] == report.to_dict()


def test_zero_duration_data_output_is_rejected() -> None:
    records = (DataOutputRecord(0, 0, 4, 4),)

    with pytest.raises(ValueError, match="positive duration"):
        OutputBandwidthReport.from_data_outputs(records)


def test_json_contains_a_fresh_copy_of_the_bandwidth_report() -> None:
    result = CreditSimulation(EXAMPLE_CONFIG).run()
    report = result.output_bandwidth

    payload = result.to_dict()
    decoded = json.loads(result.to_json())

    assert payload["output_bandwidth"] == report.to_dict()
    assert decoded == payload
    bandwidth = payload["output_bandwidth"]
    assert isinstance(bandwidth, dict)
    busy = bandwidth["busy_cycles"]
    assert isinstance(busy, list)
    busy.clear()
    assert result.output_bandwidth.busy_cycles == report.busy_cycles
    assert result.to_dict()["output_bandwidth"] == report.to_dict()


def random_configs(*, seed: int, count: int):
    rng = random.Random(seed)
    for _ in range(count):
        packet_sizes = tuple(rng.randint(1, 4) for _ in range(rng.randint(1, 6)))
        largest_packet = max(packet_sizes)
        yield SimulationConfig(
            packet_sizes=packet_sizes,
            initial_credits=rng.randint(largest_packet, largest_packet + 6),
            link_delay_cycles=rng.randint(0, 3),
            data_service_cycles=rng.randint(1, 3),
            sender_middle_fifo_capacity=rng.choice((-1, 1, 2, 3)),
            middle_output_fifo_capacity=rng.choice((-1, 1, 2, 3)),
        )


def test_random_runs_report_exactly_the_union_of_recorded_data_intervals() -> None:
    for config in random_configs(seed=20261219, count=300):
        result = CreditSimulation(config).run()
        report = result.output_bandwidth
        start = min(record.start_cycle for record in result.data_outputs)
        end = max(record.end_cycle for record in result.data_outputs)
        busy = {
            cycle
            for record in result.data_outputs
            for cycle in range(record.start_cycle, record.end_cycle)
        }
        idle = tuple(cycle for cycle in range(start, end) if cycle not in busy)

        assert report.window_start_cycle == start
        assert report.window_end_cycle == end
        assert report.busy_cycles == tuple(sorted(busy))
        assert report.idle_cycles == idle
        assert report.total_cycles == end - start
        assert report.busy_cycle_count + report.idle_cycle_count == report.total_cycles
        assert report.utilization == pytest.approx(len(busy) / (end - start))
