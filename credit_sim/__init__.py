"""Public API for the Credit flow-control simulation."""

from .entities import (
    DataOutputRecord,
    OutputBandwidthReport,
    Packet,
    PacketArrivalRecord,
    PacketSendRecord,
    PrechargeRefundRecord,
    SimulationConfig,
    SimulationResult,
    TimedPacket,
)
from .simulation import CreditSimulation
from .vcd import to_vcd, write_vcd
from .cli import run_equal_packet_simulation

__all__ = (
    "DataOutputRecord",
    "OutputBandwidthReport",
    "Packet",
    "PacketArrivalRecord",
    "PacketSendRecord",
    "PrechargeRefundRecord",
    "SimulationConfig",
    "SimulationResult",
    "TimedPacket",
    "CreditSimulation",
    "to_vcd",
    "write_vcd",
    "run_equal_packet_simulation",
)
