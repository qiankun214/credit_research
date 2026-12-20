# 双中间级与 RR 调度器模型

该模型在原有 Credit 流控之外增加两条延迟不同的中间路径，以及一个独立的
Round-Robin（RR）调度级：

```text
                    ┌─▶ sender_middle_a_fifo ─▶ Middle A（延迟 dA）─▶ middle_a_scheduler_fifo ─┐
Sender（按序、每周期至多 1 包）┤                                                                 ├─▶ RR Scheduler（每周期至多成功授权 1 包）
                    └─▶ sender_middle_b_fifo ─▶ Middle B（延迟 dB）─▶ middle_b_scheduler_fifo ─┘
                                                                                                      │
                                                                                                      ▼
                                                                                             scheduler_output_fifo
                                                                                                      │
                                                                                                      ▼
                                                                                    OutputLayer（单通道、逐 Data 服务 S）
```

两个中间级和调度器都是独立的组件；任一中间级的输出 FIFO 只接收对应过程标记的
Packet。现有 `CreditSimulation` 和精细模型不受影响，新模型从
`credit_sim.scheduler` 独立导入。

## 1. 使用方式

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
)
result = SchedulerCreditSimulation(config).run()

print([(r.packet_id, r.process_mark.value, r.grant_cycle)
       for r in result.scheduler_grants])
# [(0, 'middle_a', 3), (3, 'middle_b', 4), (1, 'middle_a', 5),
#  (4, 'middle_b', 6), (2, 'middle_a', 7)]
print(result.makespan)  # 8
```

`process_marks` 的第 i 个元素是第 i 个 Packet 的过程标记，合法值为
`ProcessMark.MIDDLE_A` / `"middle_a"` 和
`ProcessMark.MIDDLE_B` / `"middle_b"`。也可以直接构造
`MarkedPacket(packet_id, data_count, process_mark)`。

## 2. 组件行为

### 2.1 Sender：Credit 准入、标记分流与发包间隔

- Sender 按 `packet_id` 顺序处理 Packet。发送前调用
  `CreditPool.acquire(packet.data_count)`，成功扣除该 Packet 全部 Data 数对应
  的正 Credit。Credit 不足时等待 OutputLayer 完成 Data 后逐个返还，不会部分扣除。
- 取得 Credit 后先记录 `send_cycle = int(env.now)`，再把
  `TimedPacket(packet, send_cycle)` 放入该 Packet 标记指定的中间入口 FIFO。
  因此入口容量满时，`send_cycle` 是获得 Credit 并尝试入队的时刻，可能早于
  Packet 实际被中间级接收的时刻；等待期间 Sender 不再尝试后续 Packet，也不
  退还 Credit。
- 第 i 个 Packet 成功入队后，若还有后续 Packet，Sender 执行一次
  `timeout(1)`，下一次发送尝试最早在 `send_cycle + 1`。末包之后不额外等待。
  入口背压阻塞入队时，一周期间隔从入队成功之后开始算。
- 每个 Packet 的 `process_mark` 不变，标记不会在后续阶段被改写或轮换。

### 2.2 两个 Middle：固定路径延迟

- `MiddleDelayLayer` 分成 A、B 两个实例，分别配置 `dA` 和 `dB`。每个实例持续
  从自己的入口 FIFO 取包，并为每个 Packet 启动独立的延迟任务，互不阻塞。
- 与标记对应的延迟路径计算 `target_cycle = send_cycle + d`；若当前时刻已到或
  已超过目标时刻，则立即转发，不补造历史时间。等待到期后把 Packet 放入该路径
  的调度入口 FIFO，写入 `middle_deliveries`（成功入队时刻
  `delivery_cycle = int(env.now)`），再通知调度器。
- 因为两路延迟不同，调度器看到的到达顺序可以不同于发送顺序。若调度入口 FIFO
  已满，中间级会等待槽位，Packet 的 `delivery_cycle` 记录实际成功入队的周期，
  不记录理论到期周期。两路之间没有共用的每周期发包上限；同一路或两路都可能在
  一个周期有多个 Packet 到期并成功入队，前提是各自目的 FIFO 有空位。

### 2.3 RR Scheduler：独立、work-conserving 的授权级

- 调度器有两个按标记分开的输入 FIFO 和一个共享输出 FIFO，内部维护
  `next_mark`（初始取 `rr_start_mark`，默认 `middle_a`）、
  `next_grant_cycle`（初始为 0）和两路唤醒信号。
- 每周期最多**成功授权一个 Packet**。若两路都空则等待唤醒；醒来后直接检查
  FIFO，不依赖信号条数来计算积压量。
- 有包可调度时，若当前时刻小于 `next_grant_cycle`，先等待到该时刻再重新检查
  两路，因此等待期间首选项若到达，可以按新的优先级选择。
- 选择规则：优先取 `next_mark`；若它的 FIFO 为空而另一路非空，就立即取另一路，
  不空等一个周期。只有成功把选中的 Packet 写入输出 FIFO 后，才记录
  `scheduler_grants`（`grant_cycle` 为实际写入成功的周期），把 `next_mark`
  翻到另一标记，并设置 `next_grant_cycle = grant_cycle + 1`。
- 选中 Packet 时先从输入 FIFO 取出；如果输出 FIFO 已满，调度器阻塞在
  `put(packet)`，该包不会记录为已授权，`next_mark` 也不轮转，期间不会授权
  其他 Packet。OutputLayer 取走队头 Packet 腾出槽位后，被阻塞的写入可在同一
  周期成功，之后再按 `+1` 限制下一次成功授权的最早周期。因此 `grant_cycle`
  是成功写入输出 FIFO 的周期，可能晚于本可以到期的授权机会。

### 2.4 OutputLayer：共享串行输出

输出级直接复用原 `OutputLayer` 和 `CreditPool`。它按共享输出 FIFO 顺序逐个
Data 处理：每个 Data 占用 `data_service_cycles = S` 个 cycle，完成后记录
`data_outputs` 并返还 1 个 Credit，再开始下一个 Data。一个 Packet 的多 Data
不会并行输出；同一周期完成末尾 Data 后可立即开始下一个 Data。RR 调度器只决定
Packet 进入输出 FIFO 的次序，Data 级服务仍由该单通道串行执行。

## 3. 配置参数

`SchedulerSimulationConfig` 中的参数如下；校验发生在
`SchedulerCreditSimulation(config).run()` 开始时。

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `packet_sizes` | 必填 | 每个 Packet 的 Data 数，非空元组，元素为正整数（不接受 bool）。 |
| `process_marks` | 必填 | 与 `packet_sizes` 等长的过程标记元组，每个值须为 `middle_a` 或 `middle_b`。 |
| `initial_credits` | 必填 | 初始 Credit，非负整数且不小于 `max(packet_sizes)`，否则无法保证推进。 |
| `middle_a_delay_cycles` | 必填 | 标记 `middle_a` 的固定延迟 `dA`，非负整数。 |
| `middle_b_delay_cycles` | 必填 | 标记 `middle_b` 的固定延迟 `dB`，非负整数，且必须与 `dA` 不同。 |
| `data_service_cycles` | 必填 | 输出单个 Data 的周期数 `S`，正整数。 |
| `rr_start_mark` | `middle_a` | 初始首选项；仅影响两路同时有包时的选择，之后按成功授权轮转。 |
| `sender_middle_a_fifo_capacity` | `-1` | Sender → Middle A 的容量；`-1` 为无上限。 |
| `sender_middle_b_fifo_capacity` | `-1` | Sender → Middle B 的容量；`-1` 为无上限。 |
| `middle_a_scheduler_fifo_capacity` | `-1` | Middle A → Scheduler 的容量；`-1` 为无上限。 |
| `middle_b_scheduler_fifo_capacity` | `-1` | Middle B → Scheduler 的容量；`-1` 为无上限。 |
| `scheduler_output_fifo_capacity` | `-1` | Scheduler → OutputLayer 的容量；`-1` 为无上限。 |

五个容量分别对应模型中的五个 `simpy.Store`，每个只接受 `-1` 或正整数；`-1`
转换为 `simpy.Store` 的无限容量。Store 容量统计的是已入队、尚未被下游 `get()`
取走的 Packet 数。`scheduler_output_fifo_capacity=-1` 仅表示允许无限积压，不
改变调度器每周期至多一次成功授权的限制。

## 4. 结果与 JSON

`result` 是冻结的 `SchedulerSimulationResult`：

- `sends`：`(packet_id, process_mark, send_cycle)`，见 2.1 的记录时机。
- `middle_deliveries`：`(packet_id, process_mark, delivery_cycle)`。
- `scheduler_grants`：`(packet_id, process_mark, grant_cycle)`。
- `data_outputs`：`(packet_id, data_index, start_cycle, end_cycle)`。
- `initial_credits`、`final_credits`、`makespan`、`credit_history`。
- `rr_start_mark`：本次运行的初始首选项。
- `output_bandwidth`：共享输出通道的 `OutputBandwidthReport`，语义同原模型。

`result.to_dict()` 返回 JSON 兼容字典，`result.to_json(indent=2)` 返回 JSON 文本，
`result.save_json("out/scheduler.json")` 写入 UTF-8 文件并自动创建父目录。JSON 的
`sends`、`middle_deliveries`、`scheduler_grants`、`data_outputs` 使用上述字段名；
`process_mark` 序列化为字符串，`rr_start_mark` 同样为字符串，`credit_history` 为
数组。JSON 包含 `output_bandwidth`，不含 VCD 导出。

## 5. 验证

`tests/test_scheduler.py` 覆盖标记解析与 Packet 归一化、两路固定延迟、RR 交替
与起始偏好、空首选项不空等、Credit 等待与逐 Data 返还、输出 FIFO 满时每周期
至多一次成功授权、五组容量、非法配置、JSON 以及固定随机种子的不变量。运行：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_scheduler.py -q
.\.venv\Scripts\python.exe -m pytest -q
```

当前结果分别为 62 passed 和 234 passed。
