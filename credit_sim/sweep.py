"""Credit sweep experiment for equal-sized packets."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from .cli import (
    _capacity_int,
    _nonnegative_int,
    _positive_int,
    _require_capacity,
    _require_nonnegative,
    _require_positive,
    run_equal_packet_simulation,
)
from .yaml_support import merge_parameters, write_yaml


DEFAULT_YAML_PATH = Path("out") / "sweep.yaml"


@dataclass(frozen=True, slots=True)
class CreditSweepRow:
    """One tested initial-Credit value and its measured bandwidth utilization."""

    credits: int
    utilization: float
    busy_cycle_count: int
    total_cycles: int


def sweep_equal_packet_credits(
    *,
    packet_count: int,
    data_service_cycles: int,
    data_per_packet: int,
    link_delay_cycles: int,
    sender_middle_fifo_capacity: int = -1,
    middle_output_fifo_capacity: int = 2,
) -> tuple[CreditSweepRow, ...]:
    """Increase initial Credit from one packet's Data count until utilization is 100%.

    The upper bound is the total number of Data in flight. More initial Credit
    than that cannot change the simulation, so if the last tested value still
    does not reach 100%, the returned rows show the entire useful range.
    """
    _require_positive("packet_count", packet_count)
    _require_positive("data_service_cycles", data_service_cycles)
    _require_positive("data_per_packet", data_per_packet)
    _require_nonnegative("link_delay_cycles", link_delay_cycles)
    _require_capacity(
        "sender_middle_fifo_capacity", sender_middle_fifo_capacity
    )
    _require_capacity(
        "middle_output_fifo_capacity", middle_output_fifo_capacity
    )

    rows: list[CreditSweepRow] = []
    maximum_useful_credits = packet_count * data_per_packet
    for credits in range(data_per_packet, maximum_useful_credits + 1):
        result = run_equal_packet_simulation(
            credits=credits,
            packet_count=packet_count,
            data_service_cycles=data_service_cycles,
            data_per_packet=data_per_packet,
            link_delay_cycles=link_delay_cycles,
            sender_middle_fifo_capacity=sender_middle_fifo_capacity,
            middle_output_fifo_capacity=middle_output_fifo_capacity,
        )
        report = result.output_bandwidth
        rows.append(
            CreditSweepRow(
                credits=credits,
                utilization=report.utilization,
                busy_cycle_count=report.busy_cycle_count,
                total_cycles=report.total_cycles,
            )
        )
        if report.busy_cycle_count == report.total_cycles:
            break
    return tuple(rows)


def format_sweep_table(rows: Sequence[CreditSweepRow]) -> str:
    """Format sweep results as a plain-text table."""
    headers = ("Credit", "Bandwidth utilization", "Busy/Total cycles")
    widths = (6, 21, 17)
    header = " | ".join(
        f"{text:<{width}}" for text, width in zip(headers, widths)
    ).rstrip()
    separator = "-+-".join("-" * width for width in widths)
    lines = [header, separator]
    for row in rows:
        fraction = f"{row.busy_cycle_count}/{row.total_cycles}"
        lines.append(
            f"{row.credits:>{widths[0]}} | "
            f"{row.utilization:>{widths[1]}.2%} | "
            f"{fraction:>{widths[2]}}"
        )
    return "\n".join(lines)


_PARAMETER_NAMES = (
    "packet_count",
    "data_service_cycles",
    "data_per_packet",
    "link_delay_cycles",
    "sender_middle_fifo_capacity",
    "middle_output_fifo_capacity",
)
_REQUIRED_PARAMETERS = (
    "packet_count",
    "data_service_cycles",
    "data_per_packet",
    "link_delay_cycles",
)
_DEFAULT_PARAMETERS = {
    "sender_middle_fifo_capacity": -1,
    "middle_output_fifo_capacity": 2,
}
_PARAMETER_VALIDATORS = {
    "packet_count": _require_positive,
    "data_service_cycles": _require_positive,
    "data_per_packet": _require_positive,
    "link_delay_cycles": _require_nonnegative,
    "sender_middle_fifo_capacity": _require_capacity,
    "middle_output_fifo_capacity": _require_capacity,
}


def build_parser() -> argparse.ArgumentParser:
    """Build the parser for the Credit sweep command."""
    parser = argparse.ArgumentParser(
        prog="python -m credit_sim.sweep",
        description=(
            "从每个 Packet 的 Data 数开始递增初始 Credit，"
            "直到带宽利用率达到 100%，并打印每个 Credit 的结果表。"
            "遍历参数可来自命令行，也可用 --config 从 YAML 文件读取。"
        ),
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        metavar="PATH",
        help="从 YAML 文件读取遍历参数；显式给出的命令行选项覆盖同名参数。",
    )
    parser.add_argument(
        "--packet-count",
        type=_positive_int,
        default=argparse.SUPPRESS,
        metavar="N",
        help="发送的 Packet 数量。",
    )
    parser.add_argument(
        "--data-service-cycles",
        type=_positive_int,
        default=argparse.SUPPRESS,
        metavar="N",
        help="输出每个 Data 占用的 cycle 数。",
    )
    parser.add_argument(
        "--data-per-packet",
        type=_positive_int,
        default=argparse.SUPPRESS,
        metavar="N",
        help="每个 Packet 包含的 Data 数量；也是遍历的起始 Credit。",
    )
    parser.add_argument(
        "--link-delay-cycles",
        type=_nonnegative_int,
        default=argparse.SUPPRESS,
        metavar="N",
        help="中间层对一个 Packet 的固定延迟 cycle 数。",
    )
    parser.add_argument(
        "--sender-middle-fifo-capacity",
        type=_capacity_int,
        default=argparse.SUPPRESS,
        metavar="N",
        help="Sender 到 MiddleLayer 的 Store 容量；-1 表示无上限（默认 -1）。",
    )
    parser.add_argument(
        "--middle-output-fifo-capacity",
        type=_capacity_int,
        default=argparse.SUPPRESS,
        metavar="N",
        help="MiddleLayer 到 OutputLayer 的 Store 容量；-1 表示无上限（默认 2）。",
    )
    parser.add_argument(
        "--yaml",
        nargs="?",
        const=DEFAULT_YAML_PATH,
        default=None,
        type=Path,
        metavar="PATH",
        help="将参数与遍历结果保存为 YAML；省略 PATH 时写到 out/sweep.yaml。",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse arguments, sweep initial Credit, and print the result table."""
    parser = build_parser()
    args = parser.parse_args(argv)
    cli_values = {
        name: getattr(args, name)
        for name in _PARAMETER_NAMES
        if hasattr(args, name)
    }
    try:
        parameters = merge_parameters(
            config_path=args.config,
            cli_values=cli_values,
            allowed=_PARAMETER_NAMES,
            required=_REQUIRED_PARAMETERS,
            defaults=_DEFAULT_PARAMETERS,
            validators=_PARAMETER_VALIDATORS,
        )
    except ValueError as exc:
        parser.error(str(exc))
    except OSError as exc:
        parser.error(str(exc))
    try:
        rows = sweep_equal_packet_credits(**parameters)
    except ValueError as exc:
        parser.error(str(exc))

    reached_full_utilization = (
        rows[-1].busy_cycle_count == rows[-1].total_cycles
    )
    if args.yaml is not None:
        payload = {
            "params": parameters,
            "reached_full_utilization": reached_full_utilization,
            "rows": [asdict(row) for row in rows],
        }
        try:
            write_yaml(args.yaml, payload)
        except OSError as exc:
            parser.error(str(exc))

    print(format_sweep_table(rows))
    if not reached_full_utilization:
        highest = max(row.utilization for row in rows)
        print(
            "未达到 100% 带宽利用率；"
            f"Credit 已遍历到 {rows[-1].credits}（总 Data 数），"
            f"最高利用率为 {highest:.2%}。",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
