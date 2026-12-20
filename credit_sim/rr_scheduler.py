"""Independent work-conserving round-robin scheduler."""

from __future__ import annotations

from collections.abc import Generator
from typing import TYPE_CHECKING

import simpy

from .scheduler_entities import MarkedPacket, ProcessMark

if TYPE_CHECKING:
    from .scheduler_recorder import SchedulerSimulationRecorder


class RoundRobinScheduler:
    """Grant at most one Packet per cycle across two marked input FIFOs.

    The scheduler prefers ``next_mark``. If that FIFO is empty while the other
    is not, it serves the other FIFO without spending a cycle idle. After a
    successful grant to the output FIFO, preference moves to the other mark.
    """

    def __init__(
        self,
        env: simpy.Environment,
        middle_a_input_fifo: simpy.Store,
        middle_b_input_fifo: simpy.Store,
        output_fifo: simpy.Store,
        recorder: SchedulerSimulationRecorder,
        *,
        initial_mark: ProcessMark = ProcessMark.MIDDLE_A,
    ) -> None:
        self._env = env
        self._input_fifos = {
            ProcessMark.MIDDLE_A: middle_a_input_fifo,
            ProcessMark.MIDDLE_B: middle_b_input_fifo,
        }
        self._output_fifo = output_fifo
        self._recorder = recorder
        self._next_mark = initial_mark
        self._next_grant_cycle = 0
        # Middle stages signal after every successful enqueue. Tokens may be
        # stale (the scheduler checks the FIFOs directly before waiting); stale
        # tokens are consumed immediately without advancing simulation time.
        self._wakeup = simpy.Store(env)

    def start(self) -> simpy.Process:
        """Start the single grant process."""
        return self._env.process(self._serve())

    def notify(self) -> None:
        """Signal that an input FIFO may have gained a Packet."""
        self._wakeup.put(None)

    def _serve(self) -> Generator[simpy.Event, None, None]:
        while True:
            preferred = self._next_mark
            alternate = preferred.other()
            preferred_fifo = self._input_fifos[preferred]
            alternate_fifo = self._input_fifos[alternate]
            if not preferred_fifo.items and not alternate_fifo.items:
                yield self._wakeup.get()
                continue

            now = int(self._env.now)
            if now < self._next_grant_cycle:
                yield self._env.timeout(self._next_grant_cycle - now)
                # Re-check both FIFOs at the actual grant opportunity: a
                # preferred route may have become non-empty while waiting.
                continue

            if preferred_fifo.items:
                selected = preferred
            else:
                selected = alternate

            packet = yield self._input_fifos[selected].get()
            if not isinstance(packet, MarkedPacket):
                raise TypeError("RoundRobinScheduler requires MarkedPacket inputs")
            if packet.process_mark is not selected:
                raise ValueError("Packet is in the FIFO for another process mark")

            # The selected Packet is committed; a full output FIFO blocks all
            # further grants. Preference changes only after this put succeeds.
            yield self._output_fifo.put(packet)
            self._recorder.record_scheduler_grant(
                packet.packet_id, selected, int(self._env.now)
            )
            self._next_mark = selected.other()
            self._next_grant_cycle = int(self._env.now) + 1


__all__ = ("RoundRobinScheduler",)
