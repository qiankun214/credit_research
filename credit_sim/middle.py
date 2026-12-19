"""The MiddleLayer forwarding process."""

from __future__ import annotations

from collections.abc import Generator
from typing import TYPE_CHECKING

import simpy

if TYPE_CHECKING:
    from .simulation import SimulationRecorder


class MiddleLayer:
    """Apply fixed per-packet delay while forwarding at most one packet per cycle."""

    def __init__(
        self,
        env: simpy.Environment,
        delay_cycles: int,
        sender_middle_fifo: simpy.Store,
        middle_output_fifo: simpy.Store,
        recorder: SimulationRecorder,
    ) -> None:
        self._env = env
        self._delay_cycles = delay_cycles
        self._sender_middle_fifo = sender_middle_fifo
        self._middle_output_fifo = middle_output_fifo
        self._recorder = recorder

    def start(self) -> simpy.Process:
        """Start the single forwarding process."""
        return self._env.process(self._forward())

    def _forward(self) -> Generator[simpy.Event, None, None]:
        next_middle_send_cycle = 0

        while True:
            timed_packet = yield self._sender_middle_fifo.get()
            packet = timed_packet.packet

            earliest_cycle = timed_packet.send_cycle + self._delay_cycles
            eligible_cycle = max(earliest_cycle, next_middle_send_cycle)
            wait_cycles = eligible_cycle - int(self._env.now)
            if wait_cycles > 0:
                yield self._env.timeout(wait_cycles)

            yield self._middle_output_fifo.put(packet)

            t_out = int(self._env.now)
            self._recorder.record_arrival(packet.packet_id, t_out)
            next_middle_send_cycle = t_out + 1
