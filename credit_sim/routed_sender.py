"""Input stage that routes marked Packets to the selected middle FIFO."""

from __future__ import annotations

from collections.abc import Generator, Sequence
from typing import TYPE_CHECKING

import simpy

from .credit import CreditPool
from .entities import TimedPacket
from .scheduler_entities import MarkedPacket, ProcessMark

if TYPE_CHECKING:
    from .scheduler_recorder import SchedulerSimulationRecorder


class RoutedSender:
    """Send marked Packets in order with Credit control and a 1-cycle gap."""

    def __init__(
        self,
        env: simpy.Environment,
        packets: Sequence[MarkedPacket],
        credits: CreditPool,
        middle_a_input_fifo: simpy.Store,
        middle_b_input_fifo: simpy.Store,
        recorder: SchedulerSimulationRecorder,
    ) -> None:
        self._env = env
        self._packets = tuple(packets)
        self._credits = credits
        self._middle_fifos = {
            ProcessMark.MIDDLE_A: middle_a_input_fifo,
            ProcessMark.MIDDLE_B: middle_b_input_fifo,
        }
        self._recorder = recorder

    def start(self) -> simpy.Process:
        """Start the single input process."""
        return self._env.process(self._send_all())

    def _send_all(self) -> Generator[simpy.Event, None, None]:
        last_index = len(self._packets) - 1
        for index, packet in enumerate(self._packets):
            yield self._credits.acquire(packet.data_count)

            send_cycle = int(self._env.now)
            self._recorder.record_send(
                packet.packet_id, packet.process_mark, send_cycle
            )

            target_fifo = self._middle_fifos[packet.process_mark]
            yield target_fifo.put(
                TimedPacket(packet=packet, send_cycle=send_cycle)
            )

            if index < last_index:
                yield self._env.timeout(1)


__all__ = ("RoutedSender",)
