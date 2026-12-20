"""A Dataflow subclass implementing the simple Credit-controlled topology.

Declare components in ``SimpleDataflow.__init__``; connect them and return the
input sequence in ``build()``. Creating an instance and calling ``run()`` is
enough: the base class handles input binding, starting, running, and VCD export.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

import simpy

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dataflow_sim import (  # noqa: E402
    CreditPool,
    CreditReturn,
    Data,
    Dataflow,
    Delayer,
    Expander,
    Packet,
    Sender,
)

TOPOLOGY_NAME = "simple_dataflow"
DEFAULT_OUTPUT = Path("out") / "simple_dataflow.vcd"
DEFAULT_INITIAL_CREDITS = 2
DEFAULT_DELAY_CYCLES = 2
INTERMEDIATE_STORE_CAPACITY = 1
DEFAULT_ITEMS = (
    Packet(
        1,
        (
            Data(11, cycles=1, credits=1),
            Data(12, cycles=2, credits=1),
        ),
        cycles=1,
    ),
    Packet(2, (Data(21, cycles=1, credits=1),), cycles=1),
)


class SimpleDataflow(Dataflow):
    """User-defined Sender -> Delayer -> Expander -> CreditReturn topology.

    ``__init__`` only declares the environment's components. Connections are
    made later in :meth:`build`, which also returns the input sequence. The
    inherited :meth:`run` invokes ``build`` once, binds those inputs to the
    Sender, starts every component, and runs the shared environment.
    """

    def __init__(
        self,
        *,
        env: simpy.Environment | None = None,
        initial_credits: int = DEFAULT_INITIAL_CREDITS,
        delay_cycles: int = DEFAULT_DELAY_CYCLES,
        items: Sequence[Packet | Data] | None = None,
        name: str | None = None,
    ) -> None:
        super().__init__(env=env, name=name)
        self.initial_credits = initial_credits
        self.delay_cycles = delay_cycles
        self._pending_items = DEFAULT_ITEMS if items is None else items

        # Declare components in VCD scope order. No queues are wired here and
        # the Sender receives no input sequence until build() is called.
        pool = CreditPool(
            self.env, initial_credits, name="credit_pool"
        )
        sender = Sender(self.env, credits=pool, name="sender")
        delayer = Delayer(self.env, delay_cycles, name="delayer")
        expander = Expander(self.env, name="expander")
        returner = CreditReturn(
            self.env, pool, name="credit_return"
        )
        self.sender = sender
        self.delayer = delayer
        self.expander = expander
        self.returner = returner
        self.pool = pool

    def build(self) -> Sequence[Packet | Data]:
        """Connect the components with capacity-1 stores and return inputs."""
        self.connect(
            self.sender,
            self.delayer,
            capacity=INTERMEDIATE_STORE_CAPACITY,
        )
        self.connect(
            self.delayer,
            self.expander,
            capacity=INTERMEDIATE_STORE_CAPACITY,
        )
        self.connect(
            self.expander,
            self.returner,
            capacity=INTERMEDIATE_STORE_CAPACITY,
        )
        return self._pending_items


def build_simple_dataflow(
    *,
    env: simpy.Environment | None = None,
    initial_credits: int = DEFAULT_INITIAL_CREDITS,
    delay_cycles: int = DEFAULT_DELAY_CYCLES,
    items: Sequence[Packet | Data] | None = None,
    name: str | None = None,
) -> SimpleDataflow:
    """Convenience wrapper returning an unprepared ``SimpleDataflow``."""
    return SimpleDataflow(
        env=env,
        initial_credits=initial_credits,
        delay_cycles=delay_cycles,
        items=items,
        name=name,
    )


def run_simple_dataflow(
    *,
    env: simpy.Environment | None = None,
    items: Sequence[Packet | Data] | None = None,
    initial_credits: int = DEFAULT_INITIAL_CREDITS,
    delay_cycles: int = DEFAULT_DELAY_CYCLES,
) -> SimpleDataflow:
    """Create, run, and return a ``SimpleDataflow`` instance."""
    return SimpleDataflow(
        env=env,
        initial_credits=initial_credits,
        delay_cycles=delay_cycles,
        items=items,
    ).run()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output",
        nargs="?",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="VCD destination (default: out/simple_dataflow.vcd)",
    )
    args = parser.parse_args(argv)

    flow = SimpleDataflow().run()
    destination = flow.write_vcd(args.output)
    print(f"topology: {flow.name}")
    print(f"sender.output_cycles: {flow.sender.recorder.output_cycles}")
    print(f"expander.output_cycles: {flow.expander.recorder.output_cycles}")
    print(f"credit_pool.credit_history: {flow.pool.credit_history}")
    print(f"credit_pool.available: {flow.pool.available}")
    print(f"vcd: {destination.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
