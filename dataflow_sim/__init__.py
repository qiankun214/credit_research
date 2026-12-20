"""Generic SimPy dataflow components built around the Credit model.

The package composes the existing ``credit_sim.credit.CreditPool`` with six
reusable pieces: data structures, a per-component Recorder, Sender, Delayer,
Expander, and CreditReturn. Components are wired by passing an upstream
``output_queue`` as the downstream ``input_queue``. The high-level
``Dataflow`` class is an inheritable topology base: subclasses declare
components in ``__init__`` and return wired connections plus the input
sequence from ``build()``; the base binds inputs, starts and runs the
components, and exports VCD.
"""

from .credit_pool import CreditPool
from .credit_return import CreditReturn
from .dataflow import Dataflow
from .delayer import Delayer
from .entities import Credit, Data, Packet, carried_credits
from .expander import Expander
from .recorder import Recoder, Record, Recorder
from .sender import Sender
from .vcd import to_vcd, write_vcd

__all__ = (
    "Credit",
    "CreditPool",
    "CreditReturn",
    "Dataflow",
    "Data",
    "Delayer",
    "Expander",
    "Packet",
    "Record",
    "Recoder",
    "Recorder",
    "Sender",
    "carried_credits",
    "to_vcd",
    "write_vcd",
)
