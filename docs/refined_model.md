# 精细 Credit 模型：延迟 → 膨胀 → 延迟

本模型是增量实现，代码按组件拆分在 `credit_sim/` 下的独立模块中，测试
位于 `tests/test_refined_model.py`。原有 `CreditSimulation`、`MiddleLayer`、
`OutputLayer` 等旧模型文件保持不变，旧模型和旧调用方式不受影响。由于
不能修改 `credit_sim/__init__.py`，新 API 通过 `credit_sim.refined` 导入。

| 文件 | 职责 |
| --- | --- |
| `credit_sim/refined_entities.py` | 配置、事件、结果及 JSON 序列化 |
| `credit_sim/refined_recorder.py` | 事件记录与不可变结果快照 |
| `credit_sim/first_delay.py` | 第一延迟与可选的同阶段超额返还通路 |
| `credit_sim/expansion.py` | Packet 到 Data 的串行膨胀 |
| `credit_sim/second_delay.py` | 逐 Data 第二延迟与真实 Credit 返还 |
| `credit_sim/refined_simulation.py` | 参数校验与各阶段装配 |
| `credit_sim/refined.py` | 公共导入门面，仅兼容导出上述组件与类型 |

## 1. 数据流

```text
Sender ──TimedPacket──▶ 第一延迟 ──Packet──▶ 膨胀 ──Data──▶ 第二延迟 ──Data──▶ 最终输出
                                          │                                  │
                                    每个 Data 占用 S                  到达即输出，每个返 1
                                     串行，一次一个 Data
```

- **Sender**：直接复用旧的 `Sender`。每个 cycle 最多发送一个 Packet，发送时
  仍按预扣数量 `R` 一次扣除 Credit；未启用预扣时按 Packet 的真实 Data 数 `k`
  一次扣除。所有 Packet 的发送受 Credit 与相邻发送间隔 1 cycle 约束。
- **第一延迟**：对每个 Packet 独立延迟 `first_delay_cycles = D1` 个 cycle。
  没有背压时 `first_delay_arrivals` 的到达时刻为 `send_cycle + D1`；若膨胀
  输入 FIFO 已满，`put` 会等待，只有成功入队后才按实际 cycle 记录到达。
- **膨胀**：单个串行服务者，按 Packet FIFO、包内 `data_index` 递增的顺序，
  逐个产出 Data。每个 Data 先占用服务时间 `data_service_cycles = S` 个
  cycle；没有背压时输出半开区间为 `[start_cycle, start_cycle + S)`。
  若下一阶段 FIFO 已满，膨胀会在 `put` 上等待，`end_cycle` 取实际成功
  入队的 cycle，因此该 Data 的占用区间会包含被背压阻塞的时间。一个 Packet
  的 Data 连续处理，下一包可在前包最后一个 Data 成功交付的同一 cycle 开始。
  膨胀阶段**不返还真实 Credit**，只在启用膨胀出口返还模式时返还超额部分。
- **第二延迟**：对膨胀出口产出的每个 Data 独立延迟
  `second_delay_cycles = D2` 个 cycle。从膨胀出口成功接收 Data 的
  `t_e` 开始计时，其最终输出与真实 Credit 返还都在 `t_e + D2`。
- **最终输出**：第二延迟后的到达就是最终输出完成，不再有额外服务耗时。
  每完成一个 Data 输出，立即向 `CreditPool` 返还 1 个真实 Credit。同一
  Packet 的多个 Data 各自满足“膨胀完成 + D2 后各返 1”。

两个延迟阶段分别由 `first_delay_cycles`、`second_delay_cycles` 配置，互不
共用数值。膨胀没有单独的延迟参数，逐 Data 的基础占用时间就是
`data_service_cycles`。Credit 仍是发送准入控制，三个阶段间 FIFO 另有
独立容量上限：`-1` 表示无上限，正整数表示 Store 最多同时容纳的条目数；
三者默认都是 `-1`，保持原来的无界行为。

| 组件边界 | Store（内部名） | 容量字段 | 满容量时的行为 |
| --- | --- | --- | --- |
| Sender → 第一延迟 | `sender_middle_fifo` | `sender_first_delay_fifo_capacity` | Sender 已记录 `send_cycle` 并扣除 Credit，随后在 `put` 上等待；Credit 不撤回，成功入队后再等待 1 cycle 才申请下一包 |
| 第一延迟 → 膨胀 | `expansion_input_fifo` | `first_delay_expansion_fifo_capacity` | 第一延迟到期后在 `put` 上等待；成功入队才记录 `first_delay_arrivals` |
| 膨胀 → 第二延迟 | `second_delay_input_fifo` | `expansion_second_delay_fifo_capacity` | 膨胀输出在 `put` 上等待；占用区间延伸到最后一块 Data 成功入队的 cycle，第二延迟从实际入队的 cycle 起算 |

容量不改变 Packet/Data 的顺序，也不改变 Credit 守恒。发送准入、第一延迟
的独立返还通路与膨胀串行服务彼此独立；有限容量只通过 `put` 背压影响对应
阶段的等待和记录时刻。

## 2. 两种超额预扣返还模式

令 Packet 的真实 Data 数为 `k`，发送时预扣 `R` 个 Credit，其中
`R >= k`，则超额部分为 `E = R - k`。

### 2.1 第一延迟返还：`RefundMode.FIRST_DELAY`

- 在第一延迟阶段执行独立的超额返还通路。
- 目标返还时刻为 `send_cycle + precharge_refund_delay_cycles`。
- 要求 `0 <= precharge_refund_delay_cycles <= first_delay_cycles`。
- 到达目标时刻后，用一个 Credit 返还操作一次返还 `E` 个 Credit，并记录
  一条 `PrechargeRefundRecord`。该通路不等待 Packet 的延迟转发或输出。
- 当 `E == 0` 时没有超额，不产生返还记录或返还操作。

### 2.2 膨胀出口返还：`RefundMode.EXPANSION_EXIT`

- 第一延迟不再执行超额返还；`precharge_refund_delay_cycles` 在该模式下
  不被使用（即使非零也不影响时序）。
- 膨胀正常逐 Data 输出该 Packet；当**最后一个 Data** 的膨胀输出完成时，
  用一个 Credit 返还操作一次返还 `E` 个 Credit，并记录一条
  `PrechargeRefundRecord`。
- 此时只返还超额部分。真实消耗的 `k` 个 Credit 仍然分别等待第二延迟后，
  每完成一个最终 Data 输出返还 1 个。
- 若 `D2 == 0`，前序 Data 的真实返还与最后的超额返还可能落在同一 cycle；
  两者是相互独立、分别记录的 Credit 操作。

### 2.3 真实 Credit 与守恒

- 无论采用哪种返还模式，真实消耗的 Credit 都只在第二延迟后返还：
  一个 Packet 的 `k` 个 Data 各在 `膨胀完成时刻 + D2` 返还 1 个，共 `k` 个。
- 一个 Packet 在发送时扣除 `R`，之后恰好收回 `E` 个超额 Credit 与 `k` 个
  真实 Credit，因此全部输出完成后 `final_credits == initial_credits`。
- `credit_history[i]` 仍由现有 `CreditPool` 提供，表示 cycle `i` 结束时
  的可用 Credit。若同一 cycle 多次返还、扣减，只记录该 cycle 结束后的余额。

## 3. API 与配置

```python
from credit_sim.refined import (
    RefinedCreditSimulation,
    RefinedSimulationConfig,
    RefundMode,
)

config = RefinedSimulationConfig(
    packet_sizes=(1, 1, 1, 1),
    initial_credits=12,
    first_delay_cycles=2,
    second_delay_cycles=5,
    data_service_cycles=1,
    sender_precharge_credits=3,
    precharge_refund_delay_cycles=1,
    refund_mode=RefundMode.EXPANSION_EXIT,
)
result = RefinedCreditSimulation(config).run()
result.save_json("out/refined.json")
```

配置字段：

| 字段 | 含义 |
| --- | --- |
| `packet_sizes` | 按发送顺序排列的每个 Packet 的 Data 数，均为正整数且不能为空 |
| `initial_credits` | 初始 Credit；至少能满足单 Packet 的最大一次预扣（未预扣时为最大 Data 数） |
| `first_delay_cycles` | 第一延迟的固定延迟，非负整数 `D1` |
| `second_delay_cycles` | 第二延迟的固定延迟，非负整数 `D2` |
| `data_service_cycles` | 膨胀逐 Data 的串行占用时间，正整数 `S` |
| `sender_precharge_credits` | `None` 关闭预扣；否则为正整数 `R`，且 `R >=` 每个 Packet 的 Data 数 |
| `precharge_refund_delay_cycles` | 仅 `FIRST_DELAY` 模式使用的非负返还延迟，且不大于 `first_delay_cycles` |
| `refund_mode` | `RefundMode.FIRST_DELAY`（或 `"first_delay"`）或 `RefundMode.EXPANSION_EXIT`（或 `"expansion_exit"`） |
| `sender_first_delay_fifo_capacity` | Sender → 第一延迟 FIFO 容量；`-1` 无上限，正整数为上限；默认 `-1` |
| `first_delay_expansion_fifo_capacity` | 第一延迟 → 膨胀 FIFO 容量；`-1` 无上限，正整数为上限；默认 `-1` |
| `expansion_second_delay_fifo_capacity` | 膨胀 → 第二延迟 FIFO 容量；`-1` 无上限，正整数为上限；默认 `-1` |

配置与结果都是冻结 dataclass，运行前由 `_validate_config` 检查参数；非法组合
抛出 `ValueError`。

## 4. 可观察结果与 JSON

`RefinedSimulationResult` 保存以下事件（均为不可变 tuple）：

| 字段 | 一条记录的含义 |
| --- | --- |
| `sends` | Packet 预扣/扣款成功并发送：`packet_id`、`send_cycle` |
| `first_delay_arrivals` | Packet 完成第一延迟并被膨胀输入 FIFO 接收：`packet_id`、`arrival_cycle` |
| `data_outputs` | 膨胀输出一个 Data 的占用区间：`packet_id`、`data_index`、`start_cycle`、`end_cycle` |
| `data_arrivals` | Data 完成第二延迟并最终输出：`packet_id`、`data_index`、`arrival_cycle` |
| `precharge_refunds` | 一次返还全部超额 Credit：`packet_id`、`refund_cycle`、`amount` |

结果还包含 `initial_credits`、`final_credits`、`makespan`、
`refund_mode`、`credit_history`，以及根据 `data_outputs` 计算的
`output_bandwidth`（膨胀输出通道占用率）。提供 `to_dict()`、`to_json()`
与 `save_json(path)`；JSON 顶层的键与上表字段名一致。

## 5. 验证

- 基础模式对照：同一配置下两种返还模式仅超额返还时刻不同；真实 Credit
  均按膨胀完成 + `D2` 逐 Data 返还。
- 真实 Credit 时机：把初始 Credit 限制为恰好一包预扣量，确认第二包必须等
  `D2` 后前包真实 Credit 释放才能发送，而不是在膨胀出口提前发送。
- 膨胀出口返还：多 Data Packet 只在最后一个 Data 完成时一次返还全部超额，
  不为每个 Data 分批返还。
- 两个延迟独立、膨胀串行间隔、无预扣、零延迟、JSON 持久化、冻结对象与
  非法配置均有专门测试。
- 300 组随机配置（包含 Credit 受限导致的发送等待）对照独立计算的预期时间线
  及逐 cycle Credit 历史，全部通过。
- FIFO 容量：三个容量默认均为 `-1` 并分别映射到对应 Store 的无上限容量；
  非法值、正容量、第一延迟到膨胀 FIFO 满时的背压，以及膨胀出口被下游
  FIFO 阻塞时占用区间包含等待时间，均有专门测试。全量
  `pytest -q -W error`：**137 passed**。
