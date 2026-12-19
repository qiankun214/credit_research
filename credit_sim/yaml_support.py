"""YAML helpers shared by the Credit command-line tools."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml


ParameterValidator = Callable[[str, Any], None]


def load_yaml_mapping(path: str | Path) -> dict[str, Any]:
    """Read one YAML file whose top level is a key/value mapping."""
    source = Path(path)
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise OSError(f"无法读取 YAML 参数文件 {source}：{exc}") from exc
    try:
        loaded = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValueError(f"无法解析 YAML 参数文件 {source}：{exc}") from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, Mapping):
        raise ValueError(f"YAML 参数文件 {source} 的顶层必须是键值映射")
    return dict(loaded)


def merge_parameters(
    *,
    config_path: str | Path | None,
    cli_values: Mapping[str, Any],
    allowed: Sequence[str],
    required: Sequence[str],
    defaults: Mapping[str, Any],
    validators: Mapping[str, ParameterValidator],
) -> dict[str, Any]:
    """Combine defaults, an optional YAML mapping, and explicit CLI values.

    Precedence is defaults, then the YAML file, then command-line options.
    Only names in ``allowed`` are accepted, so a typo in the YAML file fails
    instead of being silently ignored. The returned mapping follows the order
    of ``allowed`` and contains the effective parameters only.
    """
    values: dict[str, Any] = dict(defaults)
    if config_path is not None:
        loaded = load_yaml_mapping(config_path)
        unknown = sorted(set(loaded) - set(allowed), key=str)
        if unknown:
            names = ", ".join(str(name) for name in unknown)
            raise ValueError(f"不支持的 YAML 参数：{names}")
        values.update(loaded)
    values.update(cli_values)
    missing = [name for name in required if name not in values]
    if missing:
        raise ValueError("缺少必填参数：" + "、".join(missing))
    parameters = {name: values[name] for name in allowed if name in values}
    for name, value in parameters.items():
        try:
            validators[name](name, value)
        except ValueError as exc:
            raise ValueError(f"参数 {name} 非法：{exc}") from exc
    return parameters


def write_yaml(path: str | Path, payload: Mapping[str, Any]) -> Path:
    """Write *payload* as UTF-8, block-style YAML and return the destination."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(
        dict(payload),
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    )
    destination.write_text(text, encoding="utf-8", newline="\n")
    return destination
