# Credit 流控 SimPy 模型

这是一个离散事件模拟工具，用来观察 Credit 驱动的数据通路：发送端按可用 Credit 整包发送，中间层施加固定延迟，输出层按单通道逐个输出 Data，并在每个 Data 完成时立即返还 1 个 Credit。

项目用 SimPy 仿真，支持记录发送、到达、Data 输出、逐周期 Credit 余额和输出带宽利用率，并可把结果导出为 JSON 或 VCD 波形。

## 环境准备

验证环境为 Windows、Python 3.12.10、uv 0.14.0。运行依赖：

| 包 | 用途 | 当前验证版本 |
| --- | --- | --- |
| `simpy` | 离散事件仿真 | 4.1.2 |
| `pyvcd` | VCD 波形导出（导入名 `vcd`） | 0.5.2 |
| `pytest` | 单元测试 | 9.2.0 |

仓库已有 `.venv` 时可直接使用。需要重建时，在本目录执行：

```powershell
uv venv
uv pip install --python .\.venv\Scripts\python.exe "simpy==4.1.2" "pyvcd==0.5.2" "pytest==9.2.0"
```

项目没有打包成可安装的 wheel 或 `pyproject.toml`，请从仓库根目录运行 Python，或自行把仓库根目录加入 `PYTHONPATH`。以下命令均假定当前目录是仓库根目录。

## 快速开始

下面的配置就是规格中的样例：依次发送三个 Packet，每个包含 `(2, 3, 1)` 个 Data，初始有 3 个 Credit，中间层延迟 2 个 cycle，每个 Data 输出耗时 2 个 cycle；输入 FIFO 无上限，输出 FIFO 最多暂存 2 个 Packet。

```python
from credit_sim import CreditSimulation, SimulationConfig

config = SimulationConfig(
    packet_sizes=(2, 3, 1),
    initial_credits=3,
    link_delay_cycles=2,
    data_service_cycles=2,
    sender_middle_fifo_capacity=-1,
    middle_output_fifo_capacity=2,
)

result = CreditSimulation(config).run()

print(result.makespan)  # 16
print([(r.packet_id, r.send_cycle) for r in result.sends])
# [(0, 0), (1, 6), (2, 10)]
print([(r.packet_id, r.arrival_cycle) for r in result.arrivals])
# [(0, 2), (1, 8), (2, 12)]
print(result.credit_history)
# (1, 1, 1, 1, 2, 2, 0, 0, 0, 0, 0, 0, 1, 1, 2, 2, 3)

report = result.output_bandwidth
print(report.busy_cycles)
# (2, 3, 4, 5, 8, 9, 10, 11, 12, 13, 14, 15)
print(report.idle_cycles)
# (6, 7)
print(f"带宽利用率：{report.utilization:.2%}")
# 带宽利用率：85.71%
```

`CreditSimulation(config)` 保存配置，每次调用 `run()` 都创建一个独立的 SimPy 环境和一次全新的仿真。

## 命令行工具

### 单次等长 Packet 仿真

单次仿真入口是 `python -m credit_sim`，用于模拟一组大小完全相同的 Packet，并在标准输出打印输出带宽利用率。例如，4 个 Packet、每个包含 2 个 Data，初始 2 个 Credit，单 Data 输出 1 cycle，中间层延迟 1 cycle：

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

输出为：

```text
带宽利用率：72.73% (8/11 cycles)
```

这次运行的统计窗口为 `[1, 12)`，共 11 个 cycle，其中 8 个有 Data 输出，带宽利用率为 `8 / 11 ≈ 0.7273`。

| 选项 | 是否必填 | 默认值 | 含义 |
| --- | --- | --- | --- |
| `--credits N` | 是 | — | 初始 Credit 数量，必须不小于每个 Packet 的 Data 数。 |
| `--packet-count N` | 是 | — | 发送的 Packet 数量。 |
| `--data-service-cycles N` | 是 | — | 输出每个 Data 占用的 cycle 数。 |
| `--data-per-packet N` | 是 | — | 每个 Packet 包含的 Data 数；所有 Packet 大小相同。 |
| `--link-delay-cycles N` | 是 | — | 中间层对每个 Packet 的固定延迟 cycle 数。 |
| `--sender-middle-fifo-capacity N` | 否 | `-1` | Sender → MiddleLayer 的 Store 容量；`-1` 表示无上限。 |
| `--middle-output-fifo-capacity N` | 否 | `2` | MiddleLayer → OutputLayer 的 Store 容量；`-1` 表示无上限。 |
| `--json [PATH]` | 否 | 不输出 | 保存 JSON 结果；只在选项后写 `--json` 时使用默认路径 `out/result.json`。 |
| `--vcd [PATH]` | 否 | 不输出 | 保存 VCD 波形；只在选项后写 `--vcd` 时使用默认路径 `out/waveform.vcd`。 |

`--json out/custom.json` 和 `--vcd out/custom.vcd` 可以指定自定义路径，父目录会自动创建。若不传 `--json` 和 `--vcd`，命令只打印利用率，不写任何结果文件。Packet 数量、Data 数量、服务时间、初始 Credit 必须是正整数，中间层延迟是非负整数，Store 容量是 `-1` 或正整数。`--credits` 小于 `--data-per-packet` 时，argparse 会报参数错误并退出。

### 在后续 CLI 中复用核心函数

参数解析与核心逻辑分离。核心函数 `run_equal_packet_simulation` 不读取 `sys.argv`、不打印内容，直接返回 `SimulationResult`，适合作为其他命令行功能的复用入口：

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
    json_path=None,   # 或 "out/result.json"
    vcd_path=None,    # 或 "out/waveform.vcd"
)

print(result.makespan)
print(result.output_bandwidth.utilization)
```

该函数把 `packet_sizes` 构造为 `(data_per_packet,) * packet_count`，执行仿真，并在 `json_path` / `vcd_path` 不为 `None` 时保存对应文件。两个输出路径不能指向同一个文件；非法数值抛出 `ValueError`。后续其他 CLI 可以复用这个函数，再按自身需求打印结果。

### 遍历 Credit 试验

遍历入口是 `python -m credit_sim.sweep`（也可简写为 `python -m credit_sim sweep`）。它沿用等长 Packet 复用函数，从 `Credit = data_per_packet` 开始，每次把初始 Credit 增加 1 并重新运行一次独立仿真；第一次达到 100% 输出带宽利用率时停止，然后打印每个已测试 Credit 的利用率表格。

例如，6 个 Packet、每个 2 个 Data、每个 Data 输出 2 cycles、中间层延迟 3 cycles，使用默认 FIFO 容量：

```powershell
.\.venv\Scripts\python.exe -m credit_sim.sweep `
  --packet-count 6 `
  --data-service-cycles 2 `
  --data-per-packet 2 `
  --link-delay-cycles 3 `
  --sender-middle-fifo-capacity -1 `
  --middle-output-fifo-capacity 2
```

输出为：

```text
Credit | Bandwidth utilization | Busy/Total cycles
-------+-----------------------+------------------
     2 |                61.54% |             24/39
     3 |                82.76% |             24/29
     4 |               100.00% |             24/24
```

`Bandwidth utilization` 是 `Busy/Total cycles` 的百分比显示，保留两位小数；是否达到 100% 以 `busy_cycle_count == total_cycles` 判定，避免显示值四舍五入造成误判。表格只记录到首次达到 100% 的那一行。

| 选项 | 是否必填 | 默认值 | 含义 |
| --- | --- | --- | --- |
| `--packet-count N` | 是 | — | 发送的 Packet 数量。 |
| `--data-service-cycles N` | 是 | — | 输出每个 Data 占用的 cycle 数。 |
| `--data-per-packet N` | 是 | — | 每个 Packet 包含的 Data 数；也是遍历的起始 Credit。 |
| `--link-delay-cycles N` | 是 | — | 中间层对每个 Packet 的固定延迟 cycle 数。 |
| `--sender-middle-fifo-capacity N` | 否 | `-1` | Sender → MiddleLayer 的 Store 容量；`-1` 表示无上限。 |
| `--middle-output-fifo-capacity N` | 否 | `2` | MiddleLayer → OutputLayer 的 Store 容量；`-1` 表示无上限。 |

遍历试验只读取配置并打印表格，不写 JSON 或 VCD 文件。数值范围与单次仿真相同。每行的统计口径仍是该次运行的 `output_bandwidth.utilization`，窗口从第一个 Data 开始输出到最后一个 Data 完成，不包含首个 Data 开始前的空闲时间。

并非所有配置都能达到 100%。当初始 Credit 等于 `packet_count * data_per_packet`（全部 Data 数）时，已经足以让所有 Packet 不再等待 Credit 返还；继续增大 Credit 不会改变仿真。因此程序最多遍历到该值：若仍未达到 100%，仍会打印完整表格，在标准错误输出最高利用率提示并返回退出码 1；达到 100% 时退出码为 0。例如，`--packet-count 4 --data-service-cycles 1 --data-per-packet 1 --link-delay-cycles 3 --sender-middle-fifo-capacity 1` 的利用率为 30.77%、66.67%、80.00%、80.00%，最高只能到 80.00%，不会无限循环。

核心函数位于 `credit_sim.sweep`，不依赖命令行参数：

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

每行是只读的 `CreditSweepRow`，包含 `credits`、`utilization`、`busy_cycle_count`、`total_cycles`。返回值按 `credits` 升序；无法达到 100% 时包含从起始 Credit 到全部 Data 数的所有行，调用方可检查末行 `busy_cycle_count == total_cycles`。

## 配置参数

`SimulationConfig` 是只读数据类，字段含义如下：

| 字段 | 默认值 | 含义与约束 |
| --- | --- | --- |
| `packet_sizes` | 无，必填 | 每个 Packet 的 Data 数量；每个元素必须是正整数。`packet_id` 按配置顺序从 0 自动编号。 |
| `initial_credits` | 无，必填 | 初始 Credit 数 `C0`，正整数。规格要求 `C0 >= max(packet_sizes)`。 |
| `link_delay_cycles` | 无，必填 | 中间层对每个 Packet 的固定延迟 `D`，非负整数。无背压时到达 cycle 为 `send_cycle + D`。 |
| `data_service_cycles` | 无，必填 | 输出层输出单个 Data 占用通道的时长 `S`，正整数。每完成一个 Data 返还 1 个 Credit。 |
| `sender_middle_fifo_capacity` | `-1` | Sender → MiddleLayer 的 FIFO 容量。`-1` 表示无上限，正整数表示可同时留在 FIFO 中的 Packet 数。 |
| `middle_output_fifo_capacity` | `2` | MiddleLayer → OutputLayer 的 FIFO 容量。`-1` 表示无上限，正整数表示可同时留在 FIFO 中的 Packet 数。 |

典型配置是输入 FIFO 无上限（`-1`）、输出 FIFO 容量为 `2`。容量统计的是已写入 FIFO 但尚未被 `get()` 取走的条目；正在被输出层处理的 Packet 已被取走，不占输出 FIFO 槽位。

`SimulationConfig` 自身不做范围校验。若 `initial_credits` 小于某个 Packet 的 Data 数，仿真可能一直等待；使用时应先满足规格约束。

## 模型行为

1. 所有 Packet 在 `t = 0` 就绪，按 `packet_sizes` 顺序排队。Sender 不能越过 Credit 不足的队头 Packet 发送后面的小包。
2. Sender 每个 cycle 最多提交 1 个 Packet。Credit 足够时一次性扣减该包的 Data 数，记录 `send_cycle`，再向输入 FIFO 写入带发送时间戳的条目。输出层每完成一个 Data，立即返还 1 个 Credit，返还的 Credit 可在同一 cycle 使用。
3. MiddleLayer 按顺序处理 Packet，每个 cycle 最多成功向输出 FIFO 写入 1 个 Packet。每个 Packet 的最早到计划时刻是 `send_cycle + D`，同时还要满足中间层每 cycle 至多发送一个的节拍。只有真正写入输出 FIFO 后才记录 `arrival_cycle`。
4. OutputLayer 是唯一输出通道，按输出 FIFO 的 Packet 顺序输出，一个 Packet 内按 `data_index` 顺序输出，不同 Packet 的 Data 不交错。若一个 Data 从 cycle `a` 开始，它占用半开区间 `[a, a + S)`，在 `a + S` 完成，并在完成 cycle 返还 1 个 Credit。
5. FIFO 满时生产者等待消费者腾出槽位，不丢包、不覆盖、不乱序。`-1` 会映射为无限容量。输入 FIFO 满会推迟后续发送；输出 FIFO 满会把实际到达推迟到成功写入的 cycle。

更完整的节拍、同 cycle 事件顺序与不变量见[模型规格](docs/spec.md)。

## 仿真结果

`CreditSimulation(config).run()` 返回只读的 `SimulationResult`：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `sends` | `tuple[PacketSendRecord, ...]` | 每个成功扣减 Credit 并准备发送的 Packet：`packet_id`、`send_cycle`。 |
| `arrivals` | `tuple[PacketArrivalRecord, ...]` | 每个成功写入输出 FIFO 的 Packet：`packet_id`、`arrival_cycle`。 |
| `data_outputs` | `tuple[DataOutputRecord, ...]` | 每个完成的 Data：`packet_id`、`data_index`、`start_cycle`、`end_cycle`；占用区间为 `[start_cycle, end_cycle)`。 |
| `initial_credits` | `int` | 初始 Credit。 |
| `final_credits` | `int` | 仿真结束时的可用 Credit。 |
| `makespan` | `int` | 最后一个 Data 完成的 cycle，也是仿真结束时刻。 |
| `credit_history` | `tuple[int, ...]` | 从 cycle 0 到 `makespan` 每个 cycle 结束、所有 Credit 操作完成后的余额；长度为 `makespan + 1`。 |
| `output_bandwidth` | `OutputBandwidthReport` | 由 `data_outputs` 计算的输出带宽报告，不参与仿真调度。 |

所有记录列表都保持实际发生顺序。若存在输入 FIFO 背压，`send_cycle` 仍是扣减 Credit 的 cycle；若存在输出 FIFO 背压，`arrival_cycle` 是成功写入输出 FIFO 的 cycle，因此可能大于 `send_cycle + D`。

## 导出 JSON

`SimulationResult` 提供三个输出方法：

```python
from pathlib import Path

payload = result.to_dict()          # JSON 兼容的 dict，每次调用返回一份新副本
text = result.to_json(indent=2)     # JSON 字符串；indent=None 时输出紧凑单行文本
path = result.save_json(Path("out/result.json"))  # 写文件并返回实际 Path
```

`to_json()` 默认缩进 2 个空格、不转义中文、拒绝 NaN/Infinity。`save_json()` 会递归创建缺失的父目录，以 UTF-8、LF 换行写出，并在结尾附加换行。

JSON 顶层结构如下：

```json
{
  "initial_credits": 3,
  "final_credits": 3,
  "makespan": 16,
  "credit_history": [1, 1, "..."],
  "output_bandwidth": {
    "window_start_cycle": 2,
    "window_end_cycle": 16,
    "total_cycles": 14,
    "busy_cycle_count": 12,
    "idle_cycle_count": 2,
    "busy_cycles": [2, 3, "..."],
    "idle_cycles": [6, 7],
    "utilization": 0.8571428571428571
  },
  "sends": [{"packet_id": 0, "send_cycle": 0}],
  "arrivals": [{"packet_id": 0, "arrival_cycle": 2}],
  "data_outputs": [
    {
      "packet_id": 0,
      "data_index": 0,
      "start_cycle": 2,
      "end_cycle": 4
    }
  ]
}
```

上例仅省略了列表中的部分元素。实际输出包含全部记录和完整周期列表。

## 输出带宽监控

`result.output_bandwidth` 返回不可变的 `OutputBandwidthReport`：

| 字段 / 属性 | 含义 |
| --- | --- |
| `window_start_cycle`、`window_end_cycle` | 统计窗口 `[首个 Data 的 start_cycle, 最后一个 Data 的 end_cycle)`。 |
| `total_cycles` | 窗口内的 cycle 总数。 |
| `busy_cycles` | 窗口内至少有一个 Data 正在输出的 cycle，按升序排列。 |
| `idle_cycles` | 窗口内没有 Data 输出的 cycle，按升序排列。 |
| `busy_cycle_count`、`idle_cycle_count` | 忙、闲 cycle 的数量，满足两者之和等于 `total_cycles`。 |
| `utilization` | 带宽利用率（时间占用率），等于 `busy_cycle_count / total_cycles`，范围为 `0.0` 到 `1.0`。 |

对规格样例，输出通道只在 `[2, 16)` 内活跃：共 14 个 cycle，其中 12 个有输出、2 个空闲，因此利用率为 `12 / 14 = 6/7 ≈ 0.8571`。没有记录任何 Data 时，报告的两个窗口边界为 `None`，计数和列表为空，`utilization` 为 `0.0`。该指标表示输出通道的时间占用率，不表示比特率。

## 导出 VCD 波形

可以把一次完成的 `SimulationResult` 投影为 VCD，不会重新运行仿真：

```python
from credit_sim import to_vcd, write_vcd

vcd_text = to_vcd(result)                         # VCD 文本
vcd_path = write_vcd(result, "out/example.vcd")   # 写文件并返回实际 Path
```

`write_vcd` 会创建缺失的父目录，以 UTF-8、LF 写出。VCD 包含 `credit`、`input_packet`、`middle_output_packet`、`output_data`、`credit_return` 五组信号。一个整数 tick 是一个抽象 cycle，文件中的 `1ns` 只是名义刻度。合法的 `CreditSimulation.run()` 结果满足输入要求；如果手工构造的结果缺少 `credit_history` 或长度不是 `makespan + 1`，会抛出 `ValueError`。

仓库还提供了直接导出现成样例的命令：

```powershell
.\.venv\Scripts\python.exe scripts\export_vcd_demo.py .\out\credit-example.vcd
```

省略输出路径时写到 `out/credit-example.vcd`。脚本运行规格样例后打印输出文件的绝对路径。信号定义、时间轴和 GTKWave 查看方法见[VCD 波形说明](docs/vcd.md)。

## 运行测试

```powershell
.\.venv\Scripts\python.exe -W error -m pytest -q
```

只运行某个测试文件：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_credit_simulation.py -q
.\.venv\Scripts\python.exe -m pytest tests\test_output_bandwidth.py -q
.\.venv\Scripts\python.exe -m pytest tests\test_vcd.py -q
.\.venv\Scripts\python.exe -m pytest tests\test_cli.py -q
.\.venv\Scripts\python.exe -m pytest tests\test_sweep.py -q
```

`tests\test_credit_simulation.py` 覆盖仿真行为、Credit 历史与 JSON 输出，`tests\test_output_bandwidth.py` 覆盖带宽监控，`tests\test_vcd.py` 覆盖 VCD 导出，`tests\test_cli.py` 覆盖等长 Packet 命令行的核心函数、参数校验和输出文件，`tests\test_sweep.py` 覆盖遍历停止条件、无法达到 100% 的边界、表格格式与两个模块入口。

## 项目结构

```text
credit_sim/
  entities.py       配置、事件记录、SimulationResult、OutputBandwidthReport、JSON 输出
  credit.py         CreditPool 及逐周期余额历史
  sender.py         Sender 进程
  middle.py         MiddleLayer 进程
  output.py         OutputLayer 进程
  simulation.py     SimulationRecorder 与 CreditSimulation 入口
  vcd.py            VCD 文本生成与写文件
  cli.py            等长 Packet 仿真核心函数与命令行参数解析
  sweep.py          Credit 遍历核心函数、表格格式与命令行参数解析
  __main__.py       python -m credit_sim 入口及 sweep 子命令分发
scripts/
  export_vcd_demo.py  规格样例的 VCD 导出示例
tests/                单元测试
docs/
  spec.md               行为规格
  implementation.md     实现设计
  vcd.md                VCD 导出的信号与时序说明
out/                    运行示例和结果文件的默认输出目录
```

库的公共符号从 `credit_sim` 顶层包导出：`CreditSimulation`、`SimulationConfig`、`SimulationResult`、`OutputBandwidthReport`、`run_equal_packet_simulation`、`to_vcd`、`write_vcd`，以及各类事件和数据记录类型。遍历试验的公共符号从 `credit_sim.sweep` 导入。

## 范围说明

当前模型只覆盖上述固定配置的核心行为：不模拟运行中新增或临时到达的 Packet，不实现超时、重传、丢包补偿、数据错误或更复杂的拥塞控制。模型输出只描述预先给定 Packet 序列的发送、到达和输出过程。
