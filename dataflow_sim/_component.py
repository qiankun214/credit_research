"""Shared queue, recorder, and lifecycle setup for dataflow components."""

from __future__ import annotations

import simpy

from .recorder import Recorder


def _validate_name(name: str) -> str:
    """Return a usable component name, rejecting blank or non-string values."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("name must be a non-empty string")
    return name


class _Component:
    """Internal base that owns the SimPy queues and recorder of a component."""

    def __init__(
        self,
        env: simpy.Environment,
        *,
        name: str,
        recorder: Recorder | None = None,
        has_input: bool = True,
        input_queue: simpy.Store | None = None,
        output_queue: simpy.Store | None = None,
    ) -> None:
        name = _validate_name(name)
        if not has_input and input_queue is not None:
            raise ValueError("this component has no input queue")
        self.env = env
        self.name = name
        self.recorder = recorder if recorder is not None else Recorder(name)
        self.recorder.bind_clock(lambda: int(env.now))
        self.recoder = self.recorder
        if has_input:
            self.input_queue = (
                input_queue if input_queue is not None else simpy.Store(env)
            )
        else:
            self.input_queue = None
        self.output_queue = (
            output_queue if output_queue is not None else simpy.Store(env)
        )
        self._started = False

    @property
    def started(self) -> bool:
        """Return whether start() has already been called."""
        return self._started

    def _mark_started(self) -> None:
        if self._started:
            raise RuntimeError(f"{type(self).__name__} has already been started")
        self._started = True
