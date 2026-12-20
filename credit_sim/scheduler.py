"""Public import facade for the dual-middle round-robin scheduling model.

The implementation is split by component:

- ``scheduler_entities``: marks, configuration, records, and JSON output
- ``scheduler_recorder``: event collection and immutable result snapshots
- ``routed_sender``: input-stage Credit control and marked-Packet routing
- ``middle_delay``: one fixed-delay middle stage for a process mark
- ``rr_scheduler``: independent work-conserving round-robin stage
- ``scheduler_simulation``: validation and simulation assembly

Example::

    from credit_sim.scheduler import (
        ProcessMark,
        SchedulerCreditSimulation,
        SchedulerSimulationConfig,
    )

    config = SchedulerSimulationConfig(
        packet_sizes=(1, 1, 1, 1),
        process_marks=("middle_a", "middle_b", "middle_a", "middle_b"),
        initial_credits=1,
        middle_a_delay_cycles=1,
        middle_b_delay_cycles=4,
        data_service_cycles=1,
    )
    result = SchedulerCreditSimulation(config).run()
"""

from .middle_delay import MiddleDelayLayer
from .rr_scheduler import RoundRobinScheduler
from .routed_sender import RoutedSender
from .scheduler_entities import (
    MarkedPacket,
    MiddleDeliveryRecord,
    ProcessMark,
    RoutedPacketSendRecord,
    SchedulerGrantRecord,
    SchedulerSimulationConfig,
    SchedulerSimulationResult,
)
from .scheduler_recorder import SchedulerSimulationRecorder
from .scheduler_simulation import SchedulerCreditSimulation

__all__ = (
    "MarkedPacket",
    "MiddleDelayLayer",
    "MiddleDeliveryRecord",
    "ProcessMark",
    "RoundRobinScheduler",
    "RoutedPacketSendRecord",
    "RoutedSender",
    "SchedulerCreditSimulation",
    "SchedulerGrantRecord",
    "SchedulerSimulationConfig",
    "SchedulerSimulationRecorder",
    "SchedulerSimulationResult",
)
