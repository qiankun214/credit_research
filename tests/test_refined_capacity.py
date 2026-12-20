"""FIFO capacity configuration tests for the refined Credit model."""

from __future__ import annotations

from dataclasses import replace
import math

import pytest
import simpy

from credit_sim.entities import Packet
from credit_sim.expansion import ExpansionLayer
from credit_sim.refined import (
    RefinedCreditSimulation,
    RefinedSimulationConfig,
)
from credit_sim.refined_recorder import RefinedSimulationRecorder


CAPACITY_FIELDS = (
    "sender_first_delay_fifo_capacity",
    "first_delay_expansion_fifo_capacity",
    "expansion_second_delay_fifo_capacity",
)


def _minimal_config() -> RefinedSimulationConfig:
    return RefinedSimulationConfig(
        packet_sizes=(1,),
        initial_credits=1,
        first_delay_cycles=0,
        second_delay_cycles=0,
        data_service_cycles=1,
    )


def test_all_refined_fifo_capacities_default_to_unlimited() -> None:
    config = _minimal_config()
    for field in CAPACITY_FIELDS:
        assert getattr(config, field) == -1


@pytest.mark.parametrize("field", CAPACITY_FIELDS)
@pytest.mark.parametrize("invalid", (0, -2, True, 1.5, "1", None))
def test_refined_fifo_capacity_rejects_invalid_values(
    field: str, invalid: object
) -> None:
    config = replace(_minimal_config(), **{field: invalid})
    with pytest.raises(ValueError, match=field):
        RefinedCreditSimulation(config).run()


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        ((1, 2, 3), [1, 2, 3]),
        ((-1, -1, -1), [math.inf, math.inf, math.inf]),
    ],
)
def test_refined_fifo_capacities_are_applied_to_the_three_stores(
    monkeypatch: pytest.MonkeyPatch,
    configured: tuple[int, int, int],
    expected: list[float | int],
) -> None:
    real_store = simpy.Store
    observed: list[float | int] = []

    class RecordingStore(real_store):  # type: ignore[misc, valid-type]
        def __init__(
            self, env: simpy.Environment, capacity: float | int = float("inf")
        ) -> None:
            observed.append(capacity)
            super().__init__(env, capacity)

    monkeypatch.setattr("credit_sim.refined_simulation.simpy.Store", RecordingStore)
    config = replace(
        _minimal_config(),
        **dict(zip(CAPACITY_FIELDS, configured, strict=True)),
    )

    result = RefinedCreditSimulation(config).run()

    assert observed == expected
    assert result.final_credits == 1
    assert result.makespan == 1


@pytest.mark.parametrize(
    ("capacity", "expected_arrivals"),
    [
        (-1, (0, 1, 2)),
        (2, (0, 1, 2)),
        (1, (0, 1, 5)),
    ],
)
def test_first_delay_to_expansion_fifo_backpressure_delays_admission(
    capacity: int, expected_arrivals: tuple[int, int, int]
) -> None:
    config = RefinedSimulationConfig(
        packet_sizes=(1, 1, 1),
        initial_credits=3,
        first_delay_cycles=0,
        second_delay_cycles=0,
        data_service_cycles=5,
        first_delay_expansion_fifo_capacity=capacity,
    )

    result = RefinedCreditSimulation(config).run()

    assert tuple(
        record.arrival_cycle for record in result.first_delay_arrivals
    ) == expected_arrivals
    # Once a Packet is admitted, bounded waiting does not alter the serial
    # Expansion output or the final completion time in this configuration.
    assert [
        (record.start_cycle, record.end_cycle) for record in result.data_outputs
    ] == [(0, 5), (5, 10), (10, 15)]
    assert tuple(record.arrival_cycle for record in result.data_arrivals) == (
        5,
        10,
        15,
    )
    assert result.final_credits == 3
    assert result.makespan == 15


def test_expansion_output_interval_includes_blocked_downstream_put() -> None:
    env = simpy.Environment()
    expansion_input_fifo = simpy.Store(env)
    second_delay_input_fifo = simpy.Store(env, capacity=1)
    expansion_input_fifo.put(Packet(packet_id=0, data_count=1))
    second_delay_input_fifo.put("occupied")
    recorder = RefinedSimulationRecorder()
    layer = ExpansionLayer(
        env,
        service_cycles=3,
        expansion_input_fifo=expansion_input_fifo,
        second_delay_input_fifo=second_delay_input_fifo,
        recorder=recorder,
    )

    def release_slot():
        yield env.timeout(5)
        yield second_delay_input_fifo.get()

    env.process(release_slot())
    layer.start()
    env.run()
    result = recorder.build_result(
        initial_credits=1,
        final_credits=1,
        makespan=int(env.now),
    )

    assert (
        result.data_outputs[0].start_cycle,
        result.data_outputs[0].end_cycle,
    ) == (0, 5)
