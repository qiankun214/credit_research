"""Public import facade for the finer-grained Credit model.

The implementation is split by component:

- ``refined_entities``: configuration, records, and result serialization
- ``refined_recorder``: event collection and immutable result snapshots
- ``first_delay``: first fixed delay and optional first-delay excess refund
- ``expansion``: serial Packet-to-Data expansion
- ``second_delay``: independent per-Data second delay and genuine refund
- ``refined_simulation``: validation and simulation assembly

Import from this module remains supported for callers that use the original
public API::

    from credit_sim.refined import (
        RefinedCreditSimulation,
        RefinedSimulationConfig,
        RefundMode,
    )
"""

from .expansion import ExpansionLayer
from .first_delay import FirstDelayLayer
from .refined_entities import (
    DataArrivalRecord,
    DataUnit,
    PacketFirstDelayArrivalRecord,
    RefinedSimulationConfig,
    RefinedSimulationResult,
    RefundMode,
)
from .refined_recorder import RefinedSimulationRecorder
from .refined_simulation import RefinedCreditSimulation
from .second_delay import SecondDelayLayer

__all__ = (
    "DataArrivalRecord",
    "DataUnit",
    "ExpansionLayer",
    "FirstDelayLayer",
    "PacketFirstDelayArrivalRecord",
    "RefinedCreditSimulation",
    "RefinedSimulationConfig",
    "RefinedSimulationRecorder",
    "RefinedSimulationResult",
    "RefundMode",
    "SecondDelayLayer",
)
