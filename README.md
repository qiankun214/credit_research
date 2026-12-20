# Credit 流控 SimPy 模型

本文只说明用法。模型使用 SimPy 仿真，Python 版本为 3.12。

## 环境准备

仓库已有 `.venv` 时直接使用；需要重建时在仓库根目录执行：

```powershell
uv venv
uv pip install --python .\.venv\Scripts\python.exe "simpy==4.1.2" "pyvcd==0.5.2" "pyyaml==6.0.2" "pytest==9.2.0"
```

以下命令均从仓库根目录运行。

## Python 调用

```python
from credit_sim import CreditSimulation, SimulationConfig

config = SimulationConfig(
    packet_sizes=(2, 3, 1),       # 每个 Packet 的 Data 数量
    initial_credits=3,             # 初始 Credit
    link_delay_cycles=2,           # 中间层固定延迟
    data_service_cycles=2,         # 每个 Data 的输出时长
    sender_middle_fifo_capacity=-1,  # -1 表示无上限
    middle_output_fifo_capacity=2,
    sender_precharge_credits=None,   # None 表示不预扣；否则每次预扣固定数量
    precharge_refund_delay_cycles=0, # 中间层目标返还延迟
)
result = CreditSimulation(config).run()

print(result.makespan)                 # 16
print(result.sends)                    # 发送记录
print(result.arrivals)                 # 实际到达记录
print(result.data_outputs)             # Data 输出记录
print(result.credit_history)           # 每个 cycle 结束时的 Credit
print(result.output_bandwidth.utilization)  # 0.8571428571428571
```

### 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `packet_sizes` | 必填 | 每个 Packet 的 Data 数量，元素为正整数。 |
| `initial_credits` | 必填 | 初始 Credit，须为正整数且不小于 `max(packet_sizes)`，否则仿真可能一直等待。 |
| `data_service_cycles` | 必填 | 输出单个 Data 占用的 cycle 数，正整数。 |
| `link_delay_cycles` | 必填 | 中间层对每个 Packet 的固定延迟，非负整数。 |
| `sender_middle_fifo_capacity` | `-1` | Sender → MiddleLayer 的 Store 容量；`-1` 为无上限。 |
| `middle_output_fifo_capacity` | `2` | MiddleLayer → OutputLayer 的 Store 容量；`-1` 为无上限。 |
| `sender_precharge_credits` | `None` | 每次发送预扣的 Credit 数；`None` 为关闭预扣，按 Packet 的 Data 数扣减。启用时须为正整数，且不小于每个 Packet 的 Data 数。 |
| `precharge_refund_delay_cycles` | `0` | MiddleLayer 的独立返还通路延迟，目标时刻为 `send_cycle + 该值`；非负整数且不大于 `link_delay_cycles`。非零时必须启用预扣。 |

`SimulationConfig` 构造时不校验参数范围；`run()` 会校验预扣参数。每次调用 `CreditSimulation(config).run()` 都会创建新的仿真。

启用预扣后，Sender 只有在可用 Credit 不少于 `sender_precharge_credits` 时才发送队头 Packet，并一次扣减该数量。MiddleLayer 从输入 FIFO 取到 Packet 后，同时启动相互独立的延迟转发通路和 Credit 返还通路，并立即继续接收后续 Packet。返还通路的目标时刻为 `send_cycle + precharge_refund_delay_cycles`，并在到达该时刻的那个 cycle 一次返还全部多扣部分（`sender_precharge_credits − packet_sizes[i]`）；它不等待链路延迟结束、前序 Packet 转发完成或输出 FIFO 腾出槽位。若取到该 Packet 时目标时刻已过，则在取到的当前 cycle 立即返还。Sender 本身不启动退款任务；每个 Data 完成时仍各返还 1 个 Credit。

```python
config = SimulationConfig(
    packet_sizes=(2, 3, 1),
    initial_credits=4,
    link_delay_cycles=5,
    data_service_cycles=2,
    sender_precharge_credits=4,        # 每次先扣 4
    precharge_refund_delay_cycles=2,   # t+2 一次返还 4 - data_count
)
result = CreditSimulation(config).run()
print(result.precharge_refunds)
```

### 结果与导出

`result.output_bandwidth` 提供输出通道的统计：

```python
report = result.output_bandwidth
print(report.window_start_cycle, report.window_end_cycle)  # 统计窗口 [start, end)
print(report.busy_cycle_count, report.idle_cycle_count, report.total_cycles)
print(report.utilization)  # busy_cycle_count / total_cycles
```

结果可保存为 JSON，也可导出 VCD 波形：

```python
from pathlib import Path
from credit_sim import to_vcd, write_vcd

payload = result.to_dict()                 # JSON 兼容的 dict
text = result.to_json(indent=2)            # JSON 字符串
result.save_json(Path("out/result.json"))  # 保存 JSON
# 或指定路径：result.save_json("out/result.json")

vcd_text = to_vcd(result)                          # VCD 文本
write_vcd(result, "out/waveform.vcd")              # 保存 VCD
```

JSON 包含 `initial_credits`、`final_credits`、`makespan`、`credit_history`、`precharge_refunds`、`output_bandwidth`、`sends`、`arrivals`、`data_outputs`。`precharge_refunds` 每项含 `packet_id`、`refund_cycle`、`amount`；未启用预扣或没有超扣时为 `[]`。`save_json` 与 `write_vcd` 会自动创建缺失的父目录。

## 命令行：单次等长 Packet 仿真

所有 Packet 包含相同数量的 Data 时，可使用 `python -m credit_sim`：

```powershell
.\.venv\Scripts\python.exe -m credit_sim `
  --credits 2 `
  --packet-count 4 `
  --data-service-cycles 1 `
  --data-per-packet 2 `
  --link-delay-cycles 1 `
  --sender-middle-fifo-capacity -1 `
  --middle-output-fifo-capacity 2 `
  --json `
  --vcd
```

输出：

```text
带宽利用率：72.73% (8/11 cycles)
```

同时写出 `out/result.json` 与 `out/waveform.vcd`。

| 选项 | 必填 | 默认值 | 含义 |
| --- | --- | --- | --- |
| `--credits N` | 是（或由 YAML 提供） | — | 初始 Credit，不能小于 `--data-per-packet`。 |
| `--packet-count N` | 是（或由 YAML 提供） | — | Packet 数量。 |
| `--data-service-cycles N` | 是（或由 YAML 提供） | — | 每个 Data 的输出时长。 |
| `--data-per-packet N` | 是（或由 YAML 提供） | — | 每个 Packet 的 Data 数。 |
| `--link-delay-cycles N` | 是（或由 YAML 提供） | — | 中间层固定延迟，非负整数。 |
| `--sender-middle-fifo-capacity N` | 否 | `-1` | 输入 Store 容量，`-1` 为无上限。 |
| `--middle-output-fifo-capacity N` | 否 | `2` | 输出 Store 容量，`-1` 为无上限。 |
| `--sender-precharge-credits N` | 否 | 不预扣 | 每个 Packet 预扣的 Credit 数；须不小于 `--data-per-packet`，且 `--credits` 不小于该值。 |
| `--precharge-refund-delay-cycles N` | 否 | `0` | MiddleLayer 独立返还通路的目标延迟，须不大于 `--link-delay-cycles`；非零时必须同时设置 `--sender-precharge-credits`。 |
| `--config PATH` | 否 | 不读取 | 从 YAML 文件读取仿真参数；显式给出的命令行选项覆盖同名参数。 |
| `--json [PATH]` | 否 | 不输出 | 保存 JSON；省略 PATH 时为 `out/result.json`。 |
| `--yaml [PATH]` | 否 | 不输出 | 保存实际参数与仿真结果；省略 PATH 时为 `out/result.yaml`。 |
| `--vcd [PATH]` | 否 | 不输出 | 保存 VCD；省略 PATH 时为 `out/waveform.vcd`。 |

不传 `--json`、`--yaml` 和 `--vcd` 时只打印利用率、不写文件。数值非法、缺少必填参数或输出路径相同时，命令报参数错误并退出。

### YAML 参数与结果

`--config PATH` 从 YAML 文件读取参数；`--yaml [PATH]` 写出 YAML，省略 PATH 时为 `out/result.yaml`。例如 `config.yaml`：

```yaml
credits: 2
packet_count: 4
data_service_cycles: 1
data_per_packet: 2
link_delay_cycles: 1
```

```powershell
.\.venv\Scripts\python.exe -m credit_sim --config config.yaml --yaml
```

终端仍打印 `带宽利用率：72.73% (8/11 cycles)`，并在 `out/result.yaml` 写出实际生效的完整参数与结果：

```yaml
params:
  credits: 2
  packet_count: 4
  data_service_cycles: 1
  data_per_packet: 2
  link_delay_cycles: 1
  sender_middle_fifo_capacity: -1
  middle_output_fifo_capacity: 2
  sender_precharge_credits: null
  precharge_refund_delay_cycles: 0
result:
  initial_credits: 2
  final_credits: 2
  makespan: 12
  # 其余字段与 result.to_dict() 相同
```

`params` 的 YAML 键使用下划线拼写：

| YAML 键 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `credits` | 是 | — | 初始 Credit，不能小于 `data_per_packet`。 |
| `packet_count` | 是 | — | Packet 数量。 |
| `data_service_cycles` | 是 | — | 每个 Data 的输出时长。 |
| `data_per_packet` | 是 | — | 每个 Packet 的 Data 数。 |
| `link_delay_cycles` | 是 | — | 中间层固定延迟，非负整数。 |
| `sender_middle_fifo_capacity` | 否 | `-1` | 输入 Store 容量，`-1` 为无上限。 |
| `middle_output_fifo_capacity` | 否 | `2` | 输出 Store 容量，`-1` 为无上限。 |
| `sender_precharge_credits` | 否 | `null` | 每个 Packet 预扣的 Credit 数；`null` 为不预扣。 |
| `precharge_refund_delay_cycles` | 否 | `0` | 独立返还通路的目标延迟；非零时须同时设置 `sender_precharge_credits`。 |

YAML 顶层必须是键值映射；整数参数须为整数，布尔值、小数和字符串会被拒绝。未知键、缺少必填键和非法取值均报参数错误（退出码 2），且不写出结果文件。显式命令行选项覆盖同名 YAML 键，YAML 未给出的非必填参数取默认值；`params` 会记录填充后的全部参数。`--yaml` 可与 `--json`、`--vcd` 同时使用，但三者的输出路径不能相同。YAML 输入输出只由命令行入口提供，`run_equal_packet_simulation(...)` 的函数签名不变。

### 在 Python 中复用

```python
from credit_sim import run_equal_packet_simulation

result = run_equal_packet_simulation(
    credits=2,
    packet_count=4,
    data_service_cycles=1,
    data_per_packet=2,
    link_delay_cycles=1,
    sender_middle_fifo_capacity=-1,
    middle_output_fifo_capacity=2,
    sender_precharge_credits=None,       # 或预扣数量
    precharge_refund_delay_cycles=0,     # 或返还延迟
    json_path=None,  # 或 "out/result.json"
    vcd_path=None,   # 或 "out/waveform.vcd"
)
```

该函数不读取命令行参数、不打印内容，直接返回 `SimulationResult`；路径非 `None` 时写出对应文件。

## 命令行：遍历 Credit

从 `Credit = data_per_packet` 开始，每次加 1 重新仿真，首次达到 100% 输出带宽利用率时停止，并打印表格：

```powershell
.\.venv\Scripts\python.exe -m credit_sim.sweep `
  --packet-count 6 `
  --data-service-cycles 2 `
  --data-per-packet 2 `
  --link-delay-cycles 3 `
  --sender-middle-fifo-capacity -1 `
  --middle-output-fifo-capacity 2
```

也可以简写为 `python -m credit_sim sweep ...`。输出：

```text
Credit | Bandwidth utilization | Busy/Total cycles
-------+-----------------------+------------------
     2 |                61.54% |             24/39
     3 |                82.76% |             24/29
     4 |               100.00% |             24/24
```

| 选项 | 必填 | 默认值 | 含义 |
| --- | --- | --- | --- |
| `--packet-count N` | 是（或由 YAML 提供） | — | Packet 数量。 |
| `--data-service-cycles N` | 是（或由 YAML 提供） | — | 每个 Data 的输出时长。 |
| `--data-per-packet N` | 是（或由 YAML 提供） | — | 每个 Packet 的 Data 数，也是起始 Credit。 |
| `--link-delay-cycles N` | 是（或由 YAML 提供） | — | 中间层固定延迟，非负整数。 |
| `--sender-middle-fifo-capacity N` | 否 | `-1` | 输入 Store 容量，`-1` 为无上限。 |
| `--middle-output-fifo-capacity N` | 否 | `2` | 输出 Store 容量，`-1` 为无上限。 |
| `--config PATH` | 否 | 不读取 | 从 YAML 文件读取遍历参数；显式给出的命令行选项覆盖同名参数。 |
| `--yaml [PATH]` | 否 | 不输出 | 保存实际遍历参数与结果；省略 PATH 时为 `out/sweep.yaml`。 |

不传 `--yaml` 时只打印表格、不写文件。是否达到 100% 以 `busy_cycle_count == total_cycles` 判定，不按显示的四舍五入值判定。

Credit 最多遍历到全部 Data 数 `packet_count * data_per_packet`，再增大不会改变仿真。若到达该上界仍未达到 100%，仍打印完整表格，在 stderr 给出最高利用率提示并返回退出码 1；达到 100% 时返回 0。

### YAML 参数与遍历结果

遍历命令的 `--config` 接受 `packet_count`、`data_service_cycles`、`data_per_packet`、`link_delay_cycles`、`sender_middle_fifo_capacity`、`middle_output_fifo_capacity`；键名、默认值、校验和“命令行覆盖 YAML、YAML 覆盖默认值”的优先级与单次仿真相同。遍历命令不接受 `credits` 等非遍历参数。例如 `sweep-config.yaml`：

```yaml
packet_count: 6
data_service_cycles: 2
data_per_packet: 2
link_delay_cycles: 3
```

```powershell
.\.venv\Scripts\python.exe -m credit_sim sweep --config sweep-config.yaml --yaml
```

终端仍打印上面的三行表格，并写出 `out/sweep.yaml`：

```yaml
params:
  packet_count: 6
  data_service_cycles: 2
  data_per_packet: 2
  link_delay_cycles: 3
  sender_middle_fifo_capacity: -1
  middle_output_fifo_capacity: 2
reached_full_utilization: true
rows:
- credits: 2
  utilization: 0.6153846153846154
  busy_cycle_count: 24
  total_cycles: 39
- credits: 3
  utilization: 0.8275862068965517
  busy_cycle_count: 24
  total_cycles: 29
- credits: 4
  utilization: 1.0
  busy_cycle_count: 24
  total_cycles: 24
```

`rows` 与终端表格逐行对应；`reached_full_utilization` 为最后一行的 `busy_cycle_count == total_cycles`。即使它为 `false`（退出码 1），也会先写出完整 YAML，再打印表格与 stderr 提示。`--yaml` 输出路径的父目录会自动创建。

### 在 Python 中复用

```python
from credit_sim.sweep import format_sweep_table, sweep_equal_packet_credits

rows = sweep_equal_packet_credits(
    packet_count=6,
    data_service_cycles=2,
    data_per_packet=2,
    link_delay_cycles=3,
)
print(format_sweep_table(rows))
```

每行是 `CreditSweepRow`，含 `credits`、`utilization`、`busy_cycle_count`、`total_cycles`。

## 双中间级与 RR 调度器模型

新增的独立模型从 `credit_sim.scheduler` 导入，结构与旧模型分开：

```python
from credit_sim.scheduler import (
    SchedulerCreditSimulation,
    SchedulerSimulationConfig,
)

config = SchedulerSimulationConfig(
    packet_sizes=(1, 1, 1, 1, 1),
    process_marks=("middle_a", "middle_a", "middle_a", "middle_b", "middle_b"),
    initial_credits=5,
    middle_a_delay_cycles=3,
    middle_b_delay_cycles=1,
    data_service_cycles=1,
    rr_start_mark="middle_a",  # 可选，默认 middle_a
)
result = SchedulerCreditSimulation(config).run()

print([(r.packet_id, r.grant_cycle) for r in result.scheduler_grants])
# [(0, 3), (3, 4), (1, 5), (4, 6), (2, 7)]
print(result.output_bandwidth.utilization)
result.save_json("out/scheduler.json")
```

每个 Packet 的 `process_mark` 选择延迟为 `dA` 或 `dB` 的中间级；两路分别进入
共享的独立 RR 调度器。调度器每周期至多成功授权一个 Packet，优先服务
`rr_start_mark` 指向的一路，为空时立即服务另一路，成功后轮转到另一路。五个
Store 容量均可配置为 `-1`（无上限）或正整数。完整语义、配置表、背压行为与
JSON 字段见 [双中间级与 RR 调度器模型](docs/scheduler_model.md)。

通用 Sender、Delayer、Expander、CreditPool、CreditReturn 组件与 Recorder
用法见 [dataflow_sim 通用数据流组件](docs/dataflow_sim.md)；其波形导出见
[dataflow_sim 的 VCD 波形](docs/dataflow_sim_vcd.md)，其中也会按数据结构
内容的 A.B.C 名称输出逐 cycle 信号。

`dataflow_sim.Dataflow` 是可继承的拓扑基类：子类在 `__init__` 中声明组件，
在 `build()` 中连接组件并返回输入序列，随后调用 `run()` 即可由基类负责
绑定输入、启动、运行及 VCD 导出。完整的继承式拓扑示例见
[simple_dataflow](docs/simple_dataflow.md)。
