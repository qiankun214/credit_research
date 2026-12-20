"""Tests for the YAML parameter and result mode of both CLI tools."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

import pytest
import yaml

from credit_sim import run_equal_packet_simulation, to_vcd
from credit_sim.cli import DEFAULT_JSON_PATH, DEFAULT_VCD_PATH
from credit_sim.cli import DEFAULT_YAML_PATH as SINGLE_DEFAULT_YAML_PATH
from credit_sim.cli import main as single_run_main
from credit_sim.sweep import (
    CreditSweepRow,
    DEFAULT_YAML_PATH as SWEEP_DEFAULT_YAML_PATH,
)
from credit_sim.sweep import (
    format_sweep_table,
    main as sweep_main,
    sweep_equal_packet_credits,
)


SINGLE_PARAMETERS = {
    "credits": 2,
    "packet_count": 4,
    "data_service_cycles": 1,
    "data_per_packet": 2,
    "link_delay_cycles": 1,
}
SINGLE_DEFAULTS = {
    "sender_middle_fifo_capacity": -1,
    "middle_output_fifo_capacity": 2,
    "sender_precharge_credits": None,
    "precharge_refund_delay_cycles": 0,
}
SWEEP_PARAMETERS = {
    "packet_count": 6,
    "data_service_cycles": 2,
    "data_per_packet": 2,
    "link_delay_cycles": 3,
}
SWEEP_DEFAULTS = {
    "sender_middle_fifo_capacity": -1,
    "middle_output_fifo_capacity": 2,
}
SINGLE_ARGUMENTS = (
    "--credits",
    "2",
    "--packet-count",
    "4",
    "--data-service-cycles",
    "1",
    "--data-per-packet",
    "2",
    "--link-delay-cycles",
    "1",
)
SINGLE_OUTPUT = "带宽利用率：72.73% (8/11 cycles)\n"


def _write_yaml(path: Path, payload: object) -> Path:
    path.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return path


def _read_yaml(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_single_run_reads_parameters_from_yaml_config(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    config = _write_yaml(tmp_path / "config.yaml", SINGLE_PARAMETERS)
    destination = tmp_path / "exports" / "from_config.yaml"

    exit_code = single_run_main(
        ["--config", str(config), "--yaml", str(destination)]
    )

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.out == SINGLE_OUTPUT
    assert captured.err == ""
    expected = run_equal_packet_simulation(**SINGLE_PARAMETERS)
    payload = _read_yaml(destination)
    assert list(payload) == ["params", "result"]
    assert payload["params"] == {**SINGLE_PARAMETERS, **SINGLE_DEFAULTS}
    assert payload["result"] == expected.to_dict()
    assert not (tmp_path / "out").exists()
    text = destination.read_text(encoding="utf-8")
    assert text.startswith("params:\n  credits: 2\n")
    assert text.endswith("\n")


def test_single_run_yaml_export_uses_default_path(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)

    exit_code = single_run_main([*SINGLE_ARGUMENTS, "--yaml"])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.out == SINGLE_OUTPUT
    assert captured.err == ""
    destination = tmp_path / SINGLE_DEFAULT_YAML_PATH
    assert destination.is_file()
    assert not (tmp_path / DEFAULT_JSON_PATH).exists()
    assert not (tmp_path / DEFAULT_VCD_PATH).exists()
    expected = run_equal_packet_simulation(**SINGLE_PARAMETERS)
    assert _read_yaml(destination) == {
        "params": {**SINGLE_PARAMETERS, **SINGLE_DEFAULTS},
        "result": expected.to_dict(),
    }


def test_explicit_cli_options_override_yaml_config(tmp_path, capsys) -> None:
    config_parameters = {
        **SINGLE_PARAMETERS,
        "sender_middle_fifo_capacity": 1,
        "sender_precharge_credits": None,
    }
    config = _write_yaml(tmp_path / "config.yaml", config_parameters)
    destination = tmp_path / "override.yaml"

    exit_code = single_run_main(
        [
            "--config",
            str(config),
            "--credits",
            "3",
            "--data-service-cycles",
            "2",
            "--sender-middle-fifo-capacity",
            "-1",
            "--yaml",
            str(destination),
        ]
    )

    assert exit_code == 0
    expected_parameters = {
        **config_parameters,
        **SINGLE_DEFAULTS,
        "credits": 3,
        "data_service_cycles": 2,
        "sender_middle_fifo_capacity": -1,
    }
    payload = _read_yaml(destination)
    assert payload["params"] == expected_parameters
    assert payload["result"] == run_equal_packet_simulation(
        **expected_parameters
    ).to_dict()


def test_yaml_config_supports_precharge_parameters(tmp_path, capsys) -> None:
    parameters = {
        "credits": 4,
        "packet_count": 3,
        "data_service_cycles": 2,
        "data_per_packet": 2,
        "link_delay_cycles": 5,
        "sender_precharge_credits": 4,
        "precharge_refund_delay_cycles": 2,
    }
    config = _write_yaml(tmp_path / "precharge.yaml", parameters)
    destination = tmp_path / "precharge_result.yaml"

    exit_code = single_run_main(
        ["--config", str(config), "--yaml", str(destination)]
    )

    assert exit_code == 0
    payload = _read_yaml(destination)
    assert payload["params"] == {**SINGLE_DEFAULTS, **parameters}
    assert payload["result"] == run_equal_packet_simulation(
        **parameters
    ).to_dict()
    assert payload["result"]["precharge_refunds"]


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (
            {
                name: value
                for name, value in SINGLE_PARAMETERS.items()
                if name != "link_delay_cycles"
            },
            "缺少必填参数：link_delay_cycles",
        ),
        (
            {**SINGLE_PARAMETERS, "unknown_option": 1},
            "不支持的 YAML 参数：unknown_option",
        ),
        ({**SINGLE_PARAMETERS, 1: "value"}, "不支持的 YAML 参数：1"),
        ({**SINGLE_PARAMETERS, "credits": "2"}, "credits"),
        ({**SINGLE_PARAMETERS, "credits": True}, "credits"),
        ({**SINGLE_PARAMETERS, "credits": 1.5}, "credits"),
        ({**SINGLE_PARAMETERS, "packet_count": 0}, "packet_count"),
        ({**SINGLE_PARAMETERS, "link_delay_cycles": -1}, "link_delay_cycles"),
        (
            {**SINGLE_PARAMETERS, "middle_output_fifo_capacity": -2},
            "middle_output_fifo_capacity",
        ),
        (
            {**SINGLE_PARAMETERS, "credits": 1},
            "--credits 不能小于 --data-per-packet",
        ),
        (
            {**SINGLE_PARAMETERS, "precharge_refund_delay_cycles": 1},
            "precharge_refund_delay_cycles",
        ),
    ],
)
def test_single_run_rejects_invalid_yaml_parameters(
    tmp_path, capsys, payload, message
) -> None:
    config = _write_yaml(tmp_path / "config.yaml", payload)
    destination = tmp_path / "out.yaml"

    with pytest.raises(SystemExit) as exc_info:
        single_run_main(
            ["--config", str(config), "--yaml", str(destination)]
        )

    assert exc_info.value.code == 2
    assert message in capsys.readouterr().err
    assert not destination.exists()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("credits: [2\n", "无法解析 YAML 参数文件"),
        ("- credits\n- 2\n", "顶层必须是键值映射"),
        ("just a string\n", "顶层必须是键值映射"),
    ],
)
def test_single_run_rejects_unusable_yaml_files(
    tmp_path, capsys, text, message
) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(text, encoding="utf-8")

    with pytest.raises(SystemExit) as exc_info:
        single_run_main(["--config", str(config)])

    assert exc_info.value.code == 2
    assert message in capsys.readouterr().err


def test_single_run_reports_missing_yaml_config(tmp_path, capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        single_run_main(["--config", str(tmp_path / "missing.yaml")])

    assert exc_info.value.code == 2
    assert "无法读取 YAML 参数文件" in capsys.readouterr().err


@pytest.mark.parametrize("other_flag", ["--json", "--vcd"])
def test_single_run_rejects_yaml_sharing_another_output_path(
    tmp_path, capsys, other_flag
) -> None:
    destination = tmp_path / "result.out"

    with pytest.raises(SystemExit) as exc_info:
        single_run_main(
            [
                *SINGLE_ARGUMENTS,
                other_flag,
                str(destination),
                "--yaml",
                str(destination),
            ]
        )

    assert exc_info.value.code == 2
    assert (
        "--yaml 不能与 --json 或 --vcd 使用同一个输出文件"
        in capsys.readouterr().err
    )
    assert not destination.exists()


def test_single_run_writes_json_vcd_and_yaml_together(tmp_path, capsys) -> None:
    json_path = tmp_path / "out" / "result.json"
    vcd_path = tmp_path / "out" / "waveform.vcd"
    yaml_path = tmp_path / "out" / "result.yaml"

    exit_code = single_run_main(
        [
            *SINGLE_ARGUMENTS,
            "--json",
            str(json_path),
            "--vcd",
            str(vcd_path),
            "--yaml",
            str(yaml_path),
        ]
    )

    assert exit_code == 0
    assert "72.73% (8/11 cycles)" in capsys.readouterr().out
    expected = run_equal_packet_simulation(**SINGLE_PARAMETERS)
    assert (
        json.loads(json_path.read_text(encoding="utf-8"))
        == expected.to_dict()
    )
    assert vcd_path.read_text(encoding="utf-8") == to_vcd(expected)
    assert _read_yaml(yaml_path) == {
        "params": {**SINGLE_PARAMETERS, **SINGLE_DEFAULTS},
        "result": expected.to_dict(),
    }


def test_both_clis_report_missing_parameters_without_config(capsys) -> None:
    with pytest.raises(SystemExit) as exc_info:
        single_run_main([])

    assert exc_info.value.code == 2
    single_error = capsys.readouterr().err
    assert "缺少必填参数：" in single_error
    for name in (
        "credits",
        "packet_count",
        "data_service_cycles",
        "data_per_packet",
        "link_delay_cycles",
    ):
        assert name in single_error

    with pytest.raises(SystemExit) as exc_info:
        sweep_main([])

    assert exc_info.value.code == 2
    sweep_error = capsys.readouterr().err
    assert "缺少必填参数：" in sweep_error
    for name in (
        "packet_count",
        "data_service_cycles",
        "data_per_packet",
        "link_delay_cycles",
    ):
        assert name in sweep_error


def test_sweep_reads_config_and_writes_default_yaml(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    config = _write_yaml(tmp_path / "sweep-config.yaml", SWEEP_PARAMETERS)

    exit_code = sweep_main(["--config", str(config), "--yaml"])

    rows = sweep_equal_packet_credits(**SWEEP_PARAMETERS)
    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""
    assert captured.out == format_sweep_table(rows) + "\n"
    destination = tmp_path / SWEEP_DEFAULT_YAML_PATH
    assert destination.is_file()
    payload = _read_yaml(destination)
    assert list(payload) == ["params", "reached_full_utilization", "rows"]
    assert payload["params"] == {**SWEEP_PARAMETERS, **SWEEP_DEFAULTS}
    assert payload["reached_full_utilization"] is True
    assert payload["rows"] == [asdict(row) for row in rows]
    assert len(payload["rows"]) == 3


def test_sweep_cli_overrides_config_and_writes_custom_yaml(
    tmp_path, capsys
) -> None:
    config = _write_yaml(tmp_path / "config.yaml", SWEEP_PARAMETERS)
    destination = tmp_path / "nested" / "rows.yaml"

    exit_code = sweep_main(
        [
            "--config",
            str(config),
            "--data-service-cycles",
            "1",
            "--sender-middle-fifo-capacity",
            "1",
            "--middle-output-fifo-capacity",
            "-1",
            "--yaml",
            str(destination),
        ]
    )

    expected_parameters = {
        **SWEEP_PARAMETERS,
        "data_service_cycles": 1,
        "sender_middle_fifo_capacity": 1,
        "middle_output_fifo_capacity": -1,
    }
    rows = sweep_equal_packet_credits(**expected_parameters)
    reached_full = rows[-1].busy_cycle_count == rows[-1].total_cycles
    assert exit_code == (0 if reached_full else 1)
    assert _read_yaml(destination) == {
        "params": expected_parameters,
        "reached_full_utilization": reached_full,
        "rows": [asdict(row) for row in rows],
    }
    assert capsys.readouterr().out == format_sweep_table(rows) + "\n"


def test_sweep_yaml_mode_records_incomplete_traversal(
    tmp_path, monkeypatch, capsys
) -> None:
    parameters = {
        "packet_count": 4,
        "data_service_cycles": 1,
        "data_per_packet": 1,
        "link_delay_cycles": 3,
        "sender_middle_fifo_capacity": 1,
    }
    # Synthetic partial traversal: real configurations in the current model
    # reach 100%, so patch the sweep to exercise the CLI's incomplete branch.
    rows = (
        CreditSweepRow(1, 4 / 13, 4, 13),
        CreditSweepRow(2, 0.75, 6, 8),
    )

    def fake_sweep(**received):
        assert received == {
            **parameters,
            "middle_output_fifo_capacity": 2,
        }
        return rows

    monkeypatch.setattr(
        "credit_sim.sweep.sweep_equal_packet_credits", fake_sweep
    )
    config = _write_yaml(tmp_path / "config.yaml", parameters)
    destination = tmp_path / "rows.yaml"

    exit_code = sweep_main(
        ["--config", str(config), "--yaml", str(destination)]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "未达到 100% 带宽利用率" in captured.err
    assert "最高利用率为 75.00%" in captured.err
    assert captured.out == format_sweep_table(rows) + "\n"
    payload = _read_yaml(destination)
    assert payload["reached_full_utilization"] is False
    assert payload["rows"] == [asdict(row) for row in rows]
    assert payload["params"] == {
        **parameters,
        "middle_output_fifo_capacity": 2,
    }


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (
            {
                name: value
                for name, value in SWEEP_PARAMETERS.items()
                if name != "link_delay_cycles"
            },
            "缺少必填参数：link_delay_cycles",
        ),
        ({"credits": 2}, "不支持的 YAML 参数：credits"),
        ({**SWEEP_PARAMETERS, "packet_count": 0}, "packet_count"),
        ({**SWEEP_PARAMETERS, "data_service_cycles": "2"}, "data_service_cycles"),
        (
            {**SWEEP_PARAMETERS, "sender_middle_fifo_capacity": 0},
            "sender_middle_fifo_capacity",
        ),
        ({**SWEEP_PARAMETERS, "link_delay_cycles": -1}, "link_delay_cycles"),
    ],
)
def test_sweep_rejects_invalid_yaml_parameters(
    tmp_path, capsys, payload, message
) -> None:
    config = _write_yaml(tmp_path / "config.yaml", payload)
    destination = tmp_path / "rows.yaml"

    with pytest.raises(SystemExit) as exc_info:
        sweep_main(["--config", str(config), "--yaml", str(destination)])

    assert exc_info.value.code == 2
    assert message in capsys.readouterr().err
    assert not destination.exists()


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("packet_count: [6\n", "无法解析 YAML 参数文件"),
        ("- 6\n- 2\n", "顶层必须是键值映射"),
    ],
)
def test_sweep_rejects_unusable_yaml_files(tmp_path, capsys, text, message) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(text, encoding="utf-8")

    with pytest.raises(SystemExit) as exc_info:
        sweep_main(["--config", str(config)])

    assert exc_info.value.code == 2
    assert message in capsys.readouterr().err


def test_module_entrypoints_run_yaml_mode_without_warnings(tmp_path) -> None:
    single_config = _write_yaml(tmp_path / "single-config.yaml", SINGLE_PARAMETERS)
    single_yaml = tmp_path / "single-result.yaml"
    completed = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            "-W",
            "error",
            "-m",
            "credit_sim",
            "--config",
            str(single_config),
            "--yaml",
            str(single_yaml),
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stderr == ""
    assert completed.stdout == SINGLE_OUTPUT
    expected_single = run_equal_packet_simulation(**SINGLE_PARAMETERS)
    assert _read_yaml(single_yaml)["result"] == expected_single.to_dict()

    sweep_config = _write_yaml(tmp_path / "sweep-config.yaml", SWEEP_PARAMETERS)
    sweep_yaml = tmp_path / "sweep-result.yaml"
    completed = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            "-W",
            "error",
            "-m",
            "credit_sim",
            "sweep",
            "--config",
            str(sweep_config),
            "--yaml",
            str(sweep_yaml),
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    rows = sweep_equal_packet_credits(**SWEEP_PARAMETERS)
    assert completed.returncode == 0, completed.stderr
    assert completed.stderr == ""
    assert completed.stdout == format_sweep_table(rows) + "\n"
    assert _read_yaml(sweep_yaml)["rows"] == [asdict(row) for row in rows]
