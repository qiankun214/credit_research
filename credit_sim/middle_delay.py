"""Fixed-delay middle stage serving one Packet's selected process mark."""

from __future__ import annotations

from collections.abc import Generator
from typing import TYPE_CHECKING

import simpy

from .entities import TimedPacket
from .scheduler_entities import MarkedPacket, ProcessMark

if TYPE_CHECKING:
    from .rr_scheduler import RoundRobinScheduler
    from .scheduler_recorder import SchedulerSimulationRecorder


class MiddleDelayLayer:
    """Delay each selected Packet independently, then enqueue it for RR."""

    def __init__(
        self,
        env: simpy.Environment,
        process_mark: ProcessMark,
        delay_cycles: int,
        input_fifo: simpy.Store,
        scheduler_input_fifo: simpy.Store,
        recorder: SchedulerSimulationRecorder,
        scheduler: RoundRobinScheduler,
    ) -> None:
        self._env = env
        self._process_mark = process_mark
        self._delay_cycles = delay_cycles
        self._input_fifo = input_fifo
        self._scheduler_input_fifo = scheduler_input_fifo
        self._recorder = recorder
        self._scheduler = scheduler

    def start(self) -> simpy.Process:
        """Start continuously receiving marked Packets for this middle stage."""
        return self._env.process(self._receive())

    def _receive(self) -> Generator[simpy.Event, None, None]:
        while True:
            timed_packet = yield self._input_fifo.get()
            self._env.process(self._delay_packet(timed_packet))

    def _delay_packet(
        self, timed_packet: TimedPacket
    ) -> Generator[simpy.Event, None, None]:
        target_cycle = timed_packet.send_cycle + self._delay_cycles
        wait_cycles = target_cycle - int(self._env.now)
        if wait_cycles > 0:
            yield self._env.timeout(wait_cycles)

        packet = timed_packet.packet
        if not isinstance(packet, MarkedPacket):
            raise TypeError("MiddleDelayLayer requires MarkedPacket inputs")
        if packet.process_mark is not self._process_mark:
            raise ValueError("Packet process mark does not match this middle stage")

        yield self._scheduler_input_fifo.put(packet)
        self._recorder.record_middle_delivery(
            packet.packet_id,
            self._process_mark,
            int(self._env.now),
        )
        self._scheduler.notify()


__all__ = ("MiddleDelayLayer",)
