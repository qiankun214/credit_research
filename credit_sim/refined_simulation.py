"""Assembly and public entry point for the refined Credit model."""

from __future__ import annotations

import simpy

from .credit import CreditPool
from .entities import Packet
from .expansion import ExpansionLayer
from .first_delay import FirstDelayLayer
from .refined_entities import (
    RefinedSimulationConfig,
    RefinedSimulationResult,
    RefundMode,
)
from .refined_recorder import RefinedSimulationRecorder
from .second_delay import SecondDelayLayer
from .sender import Sender


class RefinedCreditSimulation:
    """Create and run an independent delay → expansion → delay simulation."""

    def __init__(self, config: RefinedSimulationConfig) -> None:
        self._config = config

    def run(self) -> RefinedSimulationResult:
        """Run a fresh simulation and return its observable result."""
        config = self._config
        _validate_config(config)
        refund_mode = _normalize_refund_mode(config.refund_mode)

        env = simpy.Environment()
        recorder = RefinedSimulationRecorder()
        credits = CreditPool(env, config.initial_credits)
        packets = tuple(
            Packet(packet_id=packet_id, data_count=data_count)
            for packet_id, data_count in enumerate(config.packet_sizes)
        )

        # Credit remains the admission-control mechanism. Each component
        # boundary additionally has its own bounded FIFO when configured.
        sender_middle_fifo: simpy.Store = simpy.Store(
            env,
            capacity=_simpy_capacity(
                config.sender_first_delay_fifo_capacity
            ),
        )
        expansion_input_fifo: simpy.Store = simpy.Store(
            env,
            capacity=_simpy_capacity(
                config.first_delay_expansion_fifo_capacity
            ),
        )
        second_delay_input_fifo: simpy.Store = simpy.Store(
            env,
            capacity=_simpy_capacity(
                config.expansion_second_delay_fifo_capacity
            ),
        )

        second_delay = SecondDelayLayer(
            env,
            config.second_delay_cycles,
            second_delay_input_fifo,
            credits,
            recorder,
        )
        expansion = ExpansionLayer(
            env,
            config.data_service_cycles,
            expansion_input_fifo,
            second_delay_input_fifo,
            recorder,
            credits=credits,
            precharge_credits=config.sender_precharge_credits,
            refund_at_expansion_exit=refund_mode is RefundMode.EXPANSION_EXIT,
        )
        first_delay = FirstDelayLayer(
            env,
            config.first_delay_cycles,
            sender_middle_fifo,
            expansion_input_fifo,
            recorder,
            credits=(
                credits if refund_mode is RefundMode.FIRST_DELAY else None
            ),
            precharge_credits=(
                config.sender_precharge_credits
                if refund_mode is RefundMode.FIRST_DELAY
                else None
            ),
            precharge_refund_delay_cycles=(
                config.precharge_refund_delay_cycles
                if refund_mode is RefundMode.FIRST_DELAY
                else 0
            ),
        )
        sender = Sender(
            env,
            packets,
            credits,
            sender_middle_fifo,
            recorder,
            precharge_credits=config.sender_precharge_credits,
        )

        second_delay.start()
        expansion.start()
        first_delay.start()
        sender.start()
        env.run()

        return recorder.build_result(
            initial_credits=config.initial_credits,
            final_credits=credits.available,
            makespan=int(env.now),
            credit_history=credits.credit_history,
            refund_mode=refund_mode,
        )


def _validate_config(config: RefinedSimulationConfig) -> None:
    """Reject invalid configurations before creating any SimPy process."""
    sizes = tuple(config.packet_sizes)
    if not sizes or any(
        not _is_int(size) or size <= 0 for size in sizes
    ):
        raise ValueError("packet_sizes must contain positive integers")
    if not _is_int(config.initial_credits) or config.initial_credits < 0:
        raise ValueError("initial_credits must be a non-negative integer")
    if not _is_int(config.first_delay_cycles) or config.first_delay_cycles < 0:
        raise ValueError("first_delay_cycles must be a non-negative integer")
    if not _is_int(config.second_delay_cycles) or config.second_delay_cycles < 0:
        raise ValueError("second_delay_cycles must be a non-negative integer")
    if not _is_int(config.data_service_cycles) or config.data_service_cycles <= 0:
        raise ValueError("data_service_cycles must be a positive integer")

    for name in (
        "sender_first_delay_fifo_capacity",
        "first_delay_expansion_fifo_capacity",
        "expansion_second_delay_fifo_capacity",
    ):
        capacity = getattr(config, name)
        if not _is_int(capacity) or (capacity != -1 and capacity <= 0):
            raise ValueError(f"{name} must be -1 or a positive integer")

    # Validate even when precharge is disabled: an invalid mode is a typo.
    refund_mode = _normalize_refund_mode(config.refund_mode)
    precharge = config.sender_precharge_credits
    refund_delay = config.precharge_refund_delay_cycles

    if precharge is None:
        if refund_delay != 0:
            raise ValueError(
                "precharge_refund_delay_cycles requires sender_precharge_credits"
            )
        reservation = max(sizes)
    else:
        if not _is_int(precharge) or precharge <= 0:
            raise ValueError(
                "sender_precharge_credits must be a positive integer or None"
            )
        if any(precharge < size for size in sizes):
            raise ValueError(
                "sender_precharge_credits must be greater than or equal to "
                "every packet's data_count"
            )
        if not _is_int(refund_delay) or refund_delay < 0:
            raise ValueError(
                "precharge_refund_delay_cycles must be a non-negative integer"
            )
        if (
            refund_mode is RefundMode.FIRST_DELAY
            and refund_delay > config.first_delay_cycles
        ):
            raise ValueError(
                "precharge_refund_delay_cycles must be less than or equal to "
                "first_delay_cycles"
            )
        reservation = precharge

    # With no way to acquire the first Packet (or any later Packet), the
    # unbounded internal queues would otherwise leave a silent deadlock.
    if config.initial_credits < reservation:
        raise ValueError(
            "initial_credits must be at least the maximum reservation per Packet"
        )


def _normalize_refund_mode(value: RefundMode | str) -> RefundMode:
    if isinstance(value, RefundMode):
        return value
    try:
        return RefundMode(value)
    except (TypeError, ValueError) as error:
        valid = ", ".join(mode.value for mode in RefundMode)
        raise ValueError(f"refund_mode must be one of: {valid}") from error


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _simpy_capacity(value: int) -> float | int:
    """Translate the public -1 convention to SimPy's infinite capacity."""
    return float("inf") if value == -1 else value


__all__ = ("RefinedCreditSimulation",)
