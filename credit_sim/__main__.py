"""Run the Credit command-line tools with ``python -m credit_sim``."""

from __future__ import annotations

import sys
from collections.abc import Sequence

from .cli import main as single_run_main
from .sweep import main as sweep_main


def main(argv: Sequence[str] | None = None) -> int:
    """Dispatch ``sweep`` to the sweep tool and all other arguments to single-run."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments and arguments[0] == "sweep":
        return sweep_main(arguments[1:])
    return single_run_main(arguments)


if __name__ == "__main__":
    raise SystemExit(main())
