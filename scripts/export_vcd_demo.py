"""Run the specification example and export its recorded result as VCD."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from credit_sim import CreditSimulation, SimulationConfig, write_vcd  # noqa: E402

SPEC_EXAMPLE = SimulationConfig(
    packet_sizes=(2, 3, 1),
    initial_credits=3,
    link_delay_cycles=2,
    data_service_cycles=2,
    sender_middle_fifo_capacity=-1,
    middle_output_fifo_capacity=2,
)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output",
        nargs="?",
        type=Path,
        default=Path("out") / "credit-example.vcd",
        help="VCD destination (default: out/credit-example.vcd)",
    )
    args = parser.parse_args(argv)

    result = CreditSimulation(SPEC_EXAMPLE).run()
    destination = write_vcd(result, args.output)
    print(destination.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
