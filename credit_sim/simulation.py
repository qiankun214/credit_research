"""Assembly, event recording, and public simulation entry point."""

from __future__ import annotations

import simpy

from .credit import CreditPool
from .entities import (
    DataOutputRecord,
    Packet,
    PacketArrivalRecord,
    PacketSendRecord,
    SimulationConfig,
    SimulationResult,
)
from .middle import MiddleLayer
from .output import OutputLayer
from .sender import Sender


class SimulationRecorder:
    """Collect observable events in the order in which they occur."""

    def __init__(self) -> None:
        self._sends: list[PacketSendRecord] = []
        self._arrivals: list[PacketArrivalRecord] = []
        self._data_outputs: list[DataOutputRecord] = []

    def record_send(self, packet_id: int, cycle: int) -> None:
        """Record a packet whose credits have been acquired."""
        self._sends.append(PacketSendRecord(packet_id=packet_id, send_cycle=cycle))

    def record_arrival(self, packet_id: int, cycle: int) -> None:
        """Record a packet accepted by the output FIFO."""
        self._arrivals.append(
            PacketArrivalRecord(packet_id=packet_id, arrival_cycle=cycle)
        )

    def record_data_output(
        self,
        packet_id: int,
        data_index: int,
        start_cycle: int,
        end_cycle: int,
    ) -> None:
        """Record a completed Data output interval."""
        self._data_outputs.append(
            DataOutputRecord(
                packet_id=packet_id,
                data_index=data_index,
                start_cycle=start_cycle,
                end_cycle=end_cycle,
            )
        )

    def build_result(
        self,
        initial_credits: int,
        final_credits: int,
        makespan: int,
        credit_history: tuple[int, ...] = (),
    ) -> SimulationResult:
        """Return an immutable snapshot of all recorded events."""
        return SimulationResult(
            sends=tuple(self._sends),
            arrivals=tuple(self._arrivals),
            data_outputs=tuple(self._data_outputs),
            initial_credits=initial_credits,
            final_credits=final_credits,
            makespan=makespan,
            credit_history=credit_history,
        )


class CreditSimulation:
    """Create and run an independent simulation for a configuration."""

    def __init__(self, config: SimulationConfig) -> None:
        self._config = config

    def run(self) -> SimulationResult:
        """Run a fresh simulation and return its observable result."""
        config = self._config
        env = simpy.Environment()
        recorder = SimulationRecorder()
        credits = CreditPool(env, config.initial_credits)

        packets = tuple(
            Packet(packet_id=packet_id, data_count=data_count)
            for packet_id, data_count in enumerate(config.packet_sizes)
        )
        sender_capacity: float | int = (
            float("inf")
            if config.sender_middle_fifo_capacity == -1
            else config.sender_middle_fifo_capacity
        )
        output_capacity: float | int = (
            float("inf")
            if config.middle_output_fifo_capacity == -1
            else config.middle_output_fifo_capacity
        )
        sender_middle_fifo = simpy.Store(env, capacity=sender_capacity)
        middle_output_fifo = simpy.Store(env, capacity=output_capacity)

        output_layer = OutputLayer(
            env,
            middle_output_fifo,
            config.data_service_cycles,
            credits,
            recorder,
        )
        middle_layer = MiddleLayer(
            env,
            config.link_delay_cycles,
            sender_middle_fifo,
            middle_output_fifo,
            recorder,
        )
        sender = Sender(
            env,
            packets,
            credits,
            sender_middle_fifo,
            recorder,
        )

        output_layer.start()
        middle_layer.start()
        sender.start()
        env.run()

        return recorder.build_result(
            initial_credits=config.initial_credits,
            final_credits=credits.available,
            makespan=int(env.now),
            credit_history=credits.credit_history,
        )
