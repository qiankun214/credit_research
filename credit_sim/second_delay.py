"""Second independent per-Data delay and genuine Credit return stage."""

from __future__ import annotations

from collections.abc import Generator
from typing import TYPE_CHECKING

import simpy

from .credit import CreditPool
from .refined_entities import DataUnit

if TYPE_CHECKING:
    from .refined_recorder import RefinedSimulationRecorder


class SecondDelayLayer:
    """Delay each Data independently, then return one genuine Credit."""

    def __init__(
        self,
        env: simpy.Environment,
        delay_cycles: int,
        second_delay_input_fifo: simpy.Store,
        credits: CreditPool,
        recorder: RefinedSimulationRecorder,
    ) -> None:
        self._env = env
        self._delay_cycles = delay_cycles
        self._second_delay_input_fifo = second_delay_input_fifo
        self._credits = credits
        self._recorder = recorder

    def start(self) -> simpy.Process:
        """Start receiving emitted Data and launching independent delays."""
        return self._env.process(self._receive())

    def _receive(self) -> Generator[simpy.Event, None, None]:
        while True:
            data_unit = yield self._second_delay_input_fifo.get()
            self._env.process(self._delay_data(data_unit))

    def _delay_data(
        self, data_unit: DataUnit
    ) -> Generator[simpy.Event, None, None]:
        if self._delay_cycles > 0:
            yield self._env.timeout(self._delay_cycles)

        self._recorder.record_data_arrival(
            packet_id=data_unit.packet_id,
            data_index=data_unit.data_index,
            cycle=int(self._env.now),
        )
        # A genuine Credit is returned exactly once, after the second delay.
        yield self._credits.release(1)


__all__ = ("SecondDelayLayer",)
