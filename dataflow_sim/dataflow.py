"""Base class for declarative SimPy dataflow topologies.

Subclass :class:`Dataflow` like a small ``nn.Module``: create and attach the
components in ``__init__``, then implement ``build()`` to connect them and
return the input sequence.  The base class owns the shared environment,
discovers the attached components, binds the inputs to the Sender, starts all
components, runs the simulation, and projects the recorders to VCD.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import simpy

from ._component import _Component
from .credit_pool import CreditPool
from .entities import Data, Packet
from .sender import Sender, _normalize_items
from .vcd import to_vcd as _to_vcd
from .vcd import write_vcd as _write_vcd

DEFAULT_NAME = "dataflow"
_COMPONENT_TYPES = (_Component, CreditPool)


def _validate_manager_name(name: object) -> str:
    if not isinstance(name, str) or not name:
        raise ValueError("name must be a non-empty string")
    if any(character.isspace() for character in name):
        raise ValueError("name must not contain whitespace")
    return name


def _default_class_name(type_: type[Any]) -> str:
    """Turn ``SimpleDataflow`` into ``simple_dataflow``."""
    return re.sub(r"(?<!^)(?=[A-Z])", "_", type_.__name__).lower()


def _component_env(component: Any) -> Any:
    """Read the environment of a dataflow component or CreditPool wrapper."""
    env = getattr(component, "env", None)
    if env is None:
        env = getattr(component, "_env", None)
    return env


class Dataflow:
    """Inheritable owner of a SimPy dataflow topology.

    Parameters
    ----------
    env:
        Optional SimPy environment. When omitted the base class creates one,
        available as ``self.env`` while the subclass defines its components.
    name:
        Optional name used for default VCD filenames. When omitted, the
        snake_case form of the concrete class name is used (for example
        ``SimpleDataflow`` becomes ``"simple_dataflow"``).

    Subclasses define components in ``__init__`` after ``super().__init__()``
    and attach them as instance attributes. ``build()`` is called lazily by
    :meth:`start`, :meth:`run`, or :meth:`to_vcd`/:meth:`write_vcd`; it must
    wire the components via :meth:`connect` (or direct queue assignment) and
    return the input sequence for the unique Sender. Build runs exactly once;
    later calls to the lifecycle methods reuse that prepared topology.
    """

    def __init__(
        self,
        *,
        env: simpy.Environment | None = None,
        name: str | None = None,
    ) -> None:
        if env is None:
            env = simpy.Environment()
        elif not isinstance(env, simpy.Environment):
            raise TypeError("env must be a simpy.Environment")
        if name is None:
            name = _default_class_name(type(self))
        self.env = env
        self.name = _validate_manager_name(name)
        self._built = False
        self._started = False
        self._has_run = False
        self._items: tuple[Packet | Data, ...] = ()

    @property
    def components(self) -> tuple[Any, ...]:
        """Return components attached to ``self``, in attribute order.

        Every attached :class:`Sender`, :class:`Delayer`, :class:`Expander`,
        :class:`CreditReturn`, or :class:`CreditPool` is included once. Aliases
        to the same object do not duplicate it.
        """
        found: list[Any] = []
        seen: set[int] = set()
        for value in vars(self).values():
            if isinstance(value, _COMPONENT_TYPES) and id(value) not in seen:
                found.append(value)
                seen.add(id(value))
        return tuple(found)

    @property
    def data_components(self) -> tuple[Any, ...]:
        """Return runnable data-path components, excluding the CreditPool.

        Components are returned in the same declaration order as
        :attr:`components`.  This is a generic introspection helper: it does
        not imply that the topology is a single linear path.
        """
        return tuple(
            component
            for component in self.components
            if isinstance(component, _Component)
        )

    @property
    def intermediate_queues(self) -> tuple[Any, ...]:
        """Return shared component-to-component queues in declaration order.

        A queue is included when it is currently both an ``output_queue`` of
        a component and an ``input_queue`` of a component.  Duplicate
        references are returned once, and terminal output queues that no
        component consumes are excluded.  Before any links are wired this is
        normally an empty tuple.
        """
        input_owners: dict[int, set[int]] = {}
        for component in self.components:
            queue = getattr(component, "input_queue", None)
            if queue is not None:
                input_owners.setdefault(id(queue), set()).add(id(component))
        found: list[Any] = []
        seen: set[int] = set()
        for component in self.components:
            queue = getattr(component, "output_queue", None)
            if (
                queue is None
                or not (input_owners.get(id(queue), set()) - {id(component)})
                or id(queue) in seen
            ):
                continue
            found.append(queue)
            seen.add(id(queue))
        return tuple(found)

    @property
    def items(self) -> tuple[Packet | Data, ...]:
        """Return the immutable input sequence bound by ``build()``."""
        return self._items

    @property
    def built(self) -> bool:
        """Whether ``build()`` has prepared connections and inputs."""
        return self._built

    @property
    def started(self) -> bool:
        """Whether all runnable components have been started."""
        return self._started

    @property
    def has_run(self) -> bool:
        """Whether the shared environment has been driven to completion."""
        return self._has_run

    @property
    def default_output(self) -> Path:
        """Default VCD destination, ``out/<name>.vcd``."""
        return Path("out") / f"{self.name}.vcd"

    def connect(
        self,
        upstream: Any,
        downstream: Any,
        *,
        capacity: int | None = None,
    ) -> simpy.Store:
        """Create a shared Store and connect two components through it.

        ``capacity=None`` creates an unbounded store; an integer creates a
        bounded one. The returned Store is assigned to both
        ``upstream.output_queue`` and ``downstream.input_queue``.
        """
        if self.started:
            raise RuntimeError(
                "cannot connect components after Dataflow.start()"
            )
        if (
            not isinstance(upstream, _Component)
            or getattr(upstream, "output_queue", None) is None
        ):
            raise TypeError(
                "upstream must be a dataflow component with an output_queue"
            )
        if (
            not isinstance(downstream, _Component)
            or getattr(downstream, "input_queue", None) is None
        ):
            raise TypeError(
                "downstream must be a dataflow component with an input_queue"
            )
        if capacity is not None:
            if (
                isinstance(capacity, bool)
                or not isinstance(capacity, int)
                or capacity <= 0
            ):
                raise ValueError(
                    "capacity must be a positive integer or None"
                )
        store = simpy.Store(
            self.env,
            capacity=float("inf") if capacity is None else capacity,
        )
        upstream.output_queue = store
        downstream.input_queue = store
        return store

    def build(self) -> Sequence[Packet | Data]:
        """Wire components and return the input sequence.

        Subclasses must override this method. Connections may be defined with
        :meth:`connect` or by assigning shared queue attributes directly. The
        returned sequence is snapshot by the base class and passed to the
        unique Sender when the topology is first started or run.
        """
        raise NotImplementedError(
            "subclasses of Dataflow must implement build()"
        )

    def _validate_components(self) -> tuple[Any, ...]:
        components = self.components
        if not components:
            raise ValueError(
                "Dataflow must define at least one component in __init__"
            )
        for component in components:
            if _component_env(component) is not self.env:
                raise ValueError(
                    "all components must share the Dataflow environment"
                )
        senders = [
            component
            for component in components
            if isinstance(component, Sender)
        ]
        if len(senders) != 1:
            raise ValueError(
                "Dataflow must define exactly one Sender "
                f"(found {len(senders)})"
            )
        for component in components:
            if getattr(component, "started", False):
                raise RuntimeError(
                    f"component {component.name!r} has already been started"
                )
        return components

    def _ensure_built(self) -> None:
        if self._built:
            return
        for component in self.components:
            if getattr(component, "started", False):
                raise RuntimeError(
                    f"component {component.name!r} has already been started"
                )
        raw_items = self.build()
        try:
            items = _normalize_items(raw_items)
        except TypeError as error:
            raise TypeError(
                "build() must return a sequence of Packet or Data"
            ) from error
        components = self._validate_components()
        sender = next(
            component
            for component in components
            if isinstance(component, Sender)
        )
        sender.set_items(items)
        self._items = items
        self._built = True

    def start(self) -> Dataflow:
        """Prepare on first use and start every startable component once."""
        if self._started:
            raise RuntimeError("Dataflow has already been started")
        self._ensure_built()
        for component in self.components:
            if getattr(component, "started", False):
                raise RuntimeError(
                    f"component {component.name!r} has already been started"
                )
        for component in self.components:
            starter = getattr(component, "start", None)
            if callable(starter):
                starter()
        self._started = True
        return self

    def run(self) -> Dataflow:
        """Start if needed and run the shared environment to completion."""
        if self._has_run:
            return self
        if not self._started:
            self.start()
        self.env.run()
        self._has_run = True
        return self

    def to_vcd(self) -> str:
        """Run the simulation on first use and return VCD text."""
        if not self._has_run:
            self.run()
        return _to_vcd(self.components)

    def write_vcd(self, destination: str | Path | None = None) -> Path:
        """Run on first use and write VCD to ``destination`` or the default."""
        if not self._has_run:
            self.run()
        target = (
            self.default_output if destination is None else Path(destination)
        )
        return _write_vcd(self.components, target)

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(name={self.name!r}, "
            f"components={len(self.components)}, built={self.built}, "
            f"started={self.started}, has_run={self.has_run})"
        )


__all__ = ("DEFAULT_NAME", "Dataflow")
