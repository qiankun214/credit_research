"""Command-line tools for the Credit simulation."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .entities import SimulationConfig, SimulationResult
from .simulation import CreditSimulation
from .vcd import write_vcd
from .yaml_support import merge_parameters, write_yaml


DEFAULT_JSON_PATH = Path("out") / "result.json"
DEFAULT_VCD_PATH = Path("out") / "waveform.vcd"
DEFAULT_YAML_PATH = Path("out") / "result.yaml"


def _require_positive(name: str, value: int) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")


def _require_nonnegative(name: str, value: int) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer")


def _require_capacity(name: str, value: int) -> None:
    if (
        not isinstance(value, int)
        or isinstance(value, bool)
        or (value != -1 and value <= 0)
    ):
        raise ValueError(f"{name} must be -1 or a positive integer")


def run_equal_packet_simulation(
    *,
    credits: int,
    packet_count: int,
    data_service_cycles: int,
    data_per_packet: int,
    link_delay_cycles: int,
    sender_middle_fifo_capacity: int = -1,
    middle_output_fifo_capacity: int = 2,
    sender_precharge_credits: int | None = None,
    precharge_refund_delay_cycles: int = 0,
    json_path: str | Path | None = None,
    vcd_path: str | Path | None = None,
) -> SimulationResult:
    """Run a simulation whose packets all contain the same number of Data.

    The function is independent of argument parsing so other command-line
    tools can reuse it directly. When ``json_path`` or ``vcd_path`` is given,
    the completed result is also written in the corresponding format.
    """
    _require_positive("credits", credits)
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
    if credits < data_per_packet:
        raise ValueError("credits must be greater than or equal to data_per_packet")
    if sender_precharge_credits is None:
        if precharge_refund_delay_cycles != 0:
            raise ValueError(
                "precharge_refund_delay_cycles requires sender_precharge_credits"
            )
    else:
        _require_positive("sender_precharge_credits", sender_precharge_credits)
        _require_nonnegative(
            "precharge_refund_delay_cycles", precharge_refund_delay_cycles
        )
        if sender_precharge_credits < data_per_packet:
            raise ValueError(
                "sender_precharge_credits must be greater than or equal to "
                "data_per_packet"
            )
        if precharge_refund_delay_cycles > link_delay_cycles:
            raise ValueError(
                "precharge_refund_delay_cycles must be less than or equal to "
                "link_delay_cycles"
            )
        if credits < sender_precharge_credits:
            raise ValueError(
                "credits must be greater than or equal to "
                "sender_precharge_credits when precharge is enabled"
            )

    json_destination = None if json_path is None else Path(json_path)
    vcd_destination = None if vcd_path is None else Path(vcd_path)
    if (
        json_destination is not None
        and vcd_destination is not None
        and json_destination.resolve() == vcd_destination.resolve()
    ):
        raise ValueError("json_path and vcd_path must refer to different files")

    config = SimulationConfig(
        packet_sizes=(data_per_packet,) * packet_count,
        initial_credits=credits,
        link_delay_cycles=link_delay_cycles,
        data_service_cycles=data_service_cycles,
        sender_middle_fifo_capacity=sender_middle_fifo_capacity,
        middle_output_fifo_capacity=middle_output_fifo_capacity,
        sender_precharge_credits=sender_precharge_credits,
        precharge_refund_delay_cycles=precharge_refund_delay_cycles,
    )
    result = CreditSimulation(config).run()

    if json_destination is not None:
        result.save_json(json_destination)
    if vcd_destination is not None:
        write_vcd(result, vcd_destination)
    return result


def _positive_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("必须是正整数") from exc
    if value <= 0:
        raise argparse.ArgumentTypeError("必须是正整数")
    return value


def _nonnegative_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("必须是非负整数") from exc
    if value < 0:
        raise argparse.ArgumentTypeError("必须是非负整数")
    return value


def _capacity_int(text: str) -> int:
    try:
        value = int(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("必须是 -1 或正整数") from exc
    if value != -1 and value <= 0:
        raise argparse.ArgumentTypeError("必须是 -1 或正整数")
    return value


def _optional_positive_int(name: str, value: Any) -> None:
    if value is not None:
        _require_positive(name, value)


_PARAMETER_NAMES = (
    "credits",
    "packet_count",
    "data_service_cycles",
    "data_per_packet",
    "link_delay_cycles",
    "sender_middle_fifo_capacity",
    "middle_output_fifo_capacity",
    "sender_precharge_credits",
    "precharge_refund_delay_cycles",
)
_REQUIRED_PARAMETERS = (
    "credits",
    "packet_count",
    "data_service_cycles",
    "data_per_packet",
    "link_delay_cycles",
)
_DEFAULT_PARAMETERS = {
    "sender_middle_fifo_capacity": -1,
    "middle_output_fifo_capacity": 2,
    "sender_precharge_credits": None,
    "precharge_refund_delay_cycles": 0,
}
_PARAMETER_VALIDATORS = {
    "credits": _require_positive,
    "packet_count": _require_positive,
    "data_service_cycles": _require_positive,
    "data_per_packet": _require_positive,
    "link_delay_cycles": _require_nonnegative,
    "sender_middle_fifo_capacity": _require_capacity,
    "middle_output_fifo_capacity": _require_capacity,
    "sender_precharge_credits": _optional_positive_int,
    "precharge_refund_delay_cycles": _require_nonnegative,
}


def build_parser() -> argparse.ArgumentParser:
    """Build the parser for the equal-packet simulation command."""
    parser = argparse.ArgumentParser(
        prog="python -m credit_sim",
        description=(
            "运行等长 Packet 的 Credit 流控仿真，并打印输出带宽利用率。"
            "仿真参数可来自命令行，也可用 --config 从 YAML 文件读取。"
        ),
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        metavar="PATH",
        help="从 YAML 文件读取仿真参数；显式给出的命令行选项覆盖同名参数。",
    )
    parser.add_argument(
        "--credits",
        type=_positive_int,
        default=argparse.SUPPRESS,
        metavar="N",
        help="初始 Credit 数量，必须不小于每个 Packet 的 Data 数量。",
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
        help="每个 Packet 包含的 Data 数量；所有 Packet 使用相同大小。",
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
        "--sender-precharge-credits",
        type=_positive_int,
        default=argparse.SUPPRESS,
        metavar="N",
        help="Sender 每个 Packet 预扣的 Credit 数；默认不预扣，按真实 Data 数扣减。",
    )
    parser.add_argument(
        "--precharge-refund-delay-cycles",
        type=_nonnegative_int,
        default=argparse.SUPPRESS,
        metavar="N",
        help="MiddleLayer 独立返还通路的目标延迟，须不大于链路延迟（默认 0）。",
    )
    parser.add_argument(
        "--json",
        nargs="?",
        const=DEFAULT_JSON_PATH,
        default=None,
        type=Path,
        metavar="PATH",
        help="保存 JSON 结果；省略 PATH 时写到 out/result.json。",
    )
    parser.add_argument(
        "--vcd",
        nargs="?",
        const=DEFAULT_VCD_PATH,
        default=None,
        type=Path,
        metavar="PATH",
        help="保存 VCD 波形；省略 PATH 时写到 out/waveform.vcd。",
    )
    parser.add_argument(
        "--yaml",
        nargs="?",
        const=DEFAULT_YAML_PATH,
        default=None,
        type=Path,
        metavar="PATH",
        help="将参数与结果保存为 YAML；省略 PATH 时写到 out/result.yaml。",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse arguments, run the simulation, and print bandwidth utilization."""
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
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if parameters["credits"] < parameters["data_per_packet"]:
        parser.error("--credits 不能小于 --data-per-packet")

    if args.yaml is not None:
        yaml_destination = Path(args.yaml).resolve()
        for other in (args.json, args.vcd):
            if other is not None and Path(other).resolve() == yaml_destination:
                parser.error("--yaml 不能与 --json 或 --vcd 使用同一个输出文件")

    try:
        result = run_equal_packet_simulation(
            **parameters,
            json_path=args.json,
            vcd_path=args.vcd,
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))

    if args.yaml is not None:
        payload = {"params": parameters, "result": result.to_dict()}
        try:
            write_yaml(args.yaml, payload)
        except OSError as exc:
            parser.error(str(exc))

    report = result.output_bandwidth
    print(
        f"带宽利用率：{report.utilization:.2%} "
        f"({report.busy_cycle_count}/{report.total_cycles} cycles)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
