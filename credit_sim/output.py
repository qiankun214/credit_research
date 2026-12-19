"""The OutputLayer process."""

from __future__ import annotations

from collections.abc import Generator
from typing import TYPE_CHECKING

import simpy

from .credit import CreditPool

if TYPE_CHECKING:
    from .simulation import SimulationRecorder


class OutputLayer:
    """Serve Data serially and return one credit at each completion."""

    def __init__(
        self,
        env: simpy.Environment,
        middle_output_fifo: simpy.Store,
        service_cycles: int,
        credits: CreditPool,
        recorder: SimulationRecorder,
    ) -> None:
        self._env = env
        self._middle_output_fifo = middle_output_fifo
        self._service_cycles = service_cycles
        self._credits = credits
        self._recorder = recorder

    def start(self) -> simpy.Process:
        """Start the single consumer process."""
        return self._env.process(self._consume())

    def _consume(self) -> Generator[simpy.Event, None, None]:
        while True:
            packet = yield self._middle_output_fifo.get()

            for data_index in range(packet.data_count):
                start_cycle = int(self._env.now)
                yield self._env.timeout(self._service_cycles)
                end_cycle = int(self._env.now)

                self._recorder.record_data_output(
                    packet.packet_id,
                    data_index,
                    start_cycle,
                    end_cycle,
                )
                yield self._credits.release(1)
