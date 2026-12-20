"""Assembly and public entry point for the dual-middle RR scheduler model."""

from __future__ import annotations

import simpy

from .credit import CreditPool
from .middle_delay import MiddleDelayLayer
from .output import OutputLayer
from .rr_scheduler import RoundRobinScheduler
from .routed_sender import RoutedSender
from .scheduler_entities import (
    MarkedPacket,
    ProcessMark,
    SchedulerSimulationConfig,
    SchedulerSimulationResult,
)
from .scheduler_recorder import SchedulerSimulationRecorder


class SchedulerCreditSimulation:
    """Create and run an independent dual-middle RR scheduling simulation."""

    def __init__(self, config: SchedulerSimulationConfig) -> None:
        self._config = config

    def run(self) -> SchedulerSimulationResult:
        """Run a fresh simulation and return its observable result."""
        config = self._config
        normalized_marks, initial_mark = _validate_config(config)
        env = simpy.Environment()
        recorder = SchedulerSimulationRecorder()
        credits = CreditPool(env, config.initial_credits)

        packets = tuple(
            MarkedPacket(
                packet_id=packet_id,
                data_count=data_count,
                process_mark=process_mark,
            )
            for packet_id, (data_count, process_mark) in enumerate(
                zip(config.packet_sizes, normalized_marks, strict=True)
            )
        )

        sender_a_fifo: simpy.Store = simpy.Store(
            env,
            capacity=_simpy_capacity(config.sender_middle_a_fifo_capacity),
        )
        sender_b_fifo: simpy.Store = simpy.Store(
            env,
            capacity=_simpy_capacity(config.sender_middle_b_fifo_capacity),
        )
        scheduler_a_fifo: simpy.Store = simpy.Store(
            env,
            capacity=_simpy_capacity(config.middle_a_scheduler_fifo_capacity),
        )
        scheduler_b_fifo: simpy.Store = simpy.Store(
            env,
            capacity=_simpy_capacity(config.middle_b_scheduler_fifo_capacity),
        )
        scheduler_output_fifo: simpy.Store = simpy.Store(
            env,
            capacity=_simpy_capacity(config.scheduler_output_fifo_capacity),
        )

        output_layer = OutputLayer(
            env,
            scheduler_output_fifo,
            config.data_service_cycles,
            credits,
            recorder,  # type: ignore[arg-type]
        )
        scheduler = RoundRobinScheduler(
            env,
            scheduler_a_fifo,
            scheduler_b_fifo,
            scheduler_output_fifo,
            recorder,
            initial_mark=initial_mark,
        )
        middle_a = MiddleDelayLayer(
            env,
            ProcessMark.MIDDLE_A,
            config.middle_a_delay_cycles,
            sender_a_fifo,
            scheduler_a_fifo,
            recorder,
            scheduler,
        )
        middle_b = MiddleDelayLayer(
            env,
            ProcessMark.MIDDLE_B,
            config.middle_b_delay_cycles,
            sender_b_fifo,
            scheduler_b_fifo,
            recorder,
            scheduler,
        )
        sender = RoutedSender(
            env,
            packets,
            credits,
            sender_a_fifo,
            sender_b_fifo,
            recorder,
        )

        output_layer.start()
        scheduler.start()
        middle_a.start()
        middle_b.start()
        sender.start()
        env.run()

        return recorder.build_result(
            initial_credits=config.initial_credits,
            final_credits=credits.available,
            makespan=int(env.now),
            rr_start_mark=initial_mark,
            credit_history=credits.credit_history,
        )


def _validate_config(
    config: SchedulerSimulationConfig,
) -> tuple[tuple[ProcessMark, ...], ProcessMark]:
    """Validate both the static settings and every per-Packet route mark."""
    sizes = tuple(config.packet_sizes)
    if not sizes or any(not _is_int(size) or size <= 0 for size in sizes):
        raise ValueError("packet_sizes must contain positive integers")

    raw_marks = tuple(config.process_marks)
    if len(raw_marks) != len(sizes):
        raise ValueError(
            "process_marks must have the same length as packet_sizes"
        )
    marks: list[ProcessMark] = []
    for index, raw_mark in enumerate(raw_marks):
        try:
            marks.append(ProcessMark.parse(raw_mark))
        except ValueError as error:
            raise ValueError(
                f"process_marks[{index}] must be middle_a or middle_b"
            ) from error

    if not _is_int(config.initial_credits) or config.initial_credits < 0:
        raise ValueError("initial_credits must be a non-negative integer")
    if config.initial_credits < max(sizes):
        raise ValueError(
            "initial_credits must be at least the largest packet data_count"
        )

    if (
        not _is_int(config.middle_a_delay_cycles)
        or config.middle_a_delay_cycles < 0
    ):
        raise ValueError("middle_a_delay_cycles must be a non-negative integer")
    if (
        not _is_int(config.middle_b_delay_cycles)
        or config.middle_b_delay_cycles < 0
    ):
        raise ValueError("middle_b_delay_cycles must be a non-negative integer")
    if config.middle_a_delay_cycles == config.middle_b_delay_cycles:
        raise ValueError(
            "middle_a_delay_cycles and middle_b_delay_cycles must differ"
        )
    if not _is_int(config.data_service_cycles) or config.data_service_cycles <= 0:
        raise ValueError("data_service_cycles must be a positive integer")

    for name in (
        "sender_middle_a_fifo_capacity",
        "sender_middle_b_fifo_capacity",
        "middle_a_scheduler_fifo_capacity",
        "middle_b_scheduler_fifo_capacity",
        "scheduler_output_fifo_capacity",
    ):
        capacity = getattr(config, name)
        if not _is_int(capacity) or (capacity != -1 and capacity <= 0):
            raise ValueError(f"{name} must be -1 or a positive integer")

    try:
        initial_mark = ProcessMark.parse(config.rr_start_mark)
    except ValueError as error:
        raise ValueError("rr_start_mark must be middle_a or middle_b") from error
    return tuple(marks), initial_mark


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _simpy_capacity(value: int) -> float | int:
    """Translate the public -1 convention to SimPy's infinite capacity."""
    return float("inf") if value == -1 else value


__all__ = ("SchedulerCreditSimulation",)
