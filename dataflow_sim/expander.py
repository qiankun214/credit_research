"""Expander: split one Packet level into children, one output per slot."""

from __future__ import annotations

from collections.abc import Generator

import simpy

from ._component import _Component
from .entities import Packet
from .recorder import Recorder


class Expander(_Component):
    """Split Packets depth-first into their children in order.

    Children may be lower-level Packets or Data, and Packets may be nested.
    Each child includes the ``cycles`` time required for its output at this
    layer: Expander waits ``child.cycles`` cycles before that child is handled.
    By default (``recursive=True``) a nested Packet is fully expanded as well,
    after its own ``cycles`` wait, and only Data leaves reach the output.
    With ``recursive=False`` only the direct children are emitted; a nested
    Packet is then forwarded unchanged after its ``cycles`` wait, allowing
    layer-by-layer expansion by the caller.

    Since every structure has at least one cycle, at most one child is emitted
    per cycle. A full downstream FIFO blocks the successful output and is
    reflected in the recorded output cycle.
    """

    def __init__(
        self,
        env: simpy.Environment,
        *,
        name: str,
        recursive: bool = True,
        recorder: Recorder | None = None,
        input_queue: simpy.Store | None = None,
        output_queue: simpy.Store | None = None,
    ) -> None:
        super().__init__(
            env,
            name=name,
            recorder=recorder,
            input_queue=input_queue,
            output_queue=output_queue,
        )
        self._recursive = bool(recursive)

    def start(self) -> simpy.Process:
        """Start the single Expander process."""
        self._mark_started()
        return self.env.process(self._expand())

    def _expand(self) -> Generator[simpy.Event, None, None]:
        while True:
            packet = yield self.input_queue.get()
            if not isinstance(packet, Packet):
                raise TypeError(
                    "Expander expects Packet input; got "
                    f"{type(packet).__name__}"
                )
            self.recorder.record_input(
                int(self.env.now), packet, name=self.name
            )

            yield from self._split_packet(packet)

    def _split_packet(
        self, packet: Packet
    ) -> Generator[simpy.Event, None, None]:
        """Emit a Packet's children in order, recursing into nested Packets."""
        for child in packet.children:
            yield self.env.timeout(child.cycles)
            if isinstance(child, Packet) and self._recursive:
                yield from self._split_packet(child)
            else:
                yield self.output_queue.put(child)
                self.recorder.record_output(
                    int(self.env.now), child, name=self.name
                )


__all__ = ("Expander",)
