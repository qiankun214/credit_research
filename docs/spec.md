# Credit 流控 SimPy 模型规格

- 版本：0.3
- 日期：2026-12-19
- 状态：核心行为规格，待评审后实现
- 目标：描述一个可运行、可验证的 Credit 流控离散事件模型，只覆盖核心功能。

> v0.3 修订：两段 FIFO 的 `simpy.Store` 容量可配置，用于模拟 outstanding 缓冲限制。`sender_middle_fifo_capacity` 和 `middle_output_fifo_capacity` 取 `-1` 表示无上限，取正整数表示可同时留在该 Store 中的最大条目数；典型配置为 `-1` 和 `2`。容量满时生产者的 `put` 等待消费者 `get` 腾出槽位，因而可能延迟后续发送或到达。
>
> v0.2 修订：按评审意见，每个 cycle Sender 与 MiddleLayer 各自最多发送 1 个 Packet。Sender 不再允许在同一 cycle 连续发送多个 Packet；Credit 仍可在返还的同一 cycle 使用，但受发送名额限制。

## 1. 目标与范围

模型模拟一条由 Credit 控制发送的数据通路：

```text
待发送 packets
      │
      ▼
  ┌────────┐   整包发送，扣减 n 个 Credit   ┌────────────────┐   整包到达   ┌──────────────────┐
  │ 发送端 │ ─────────────────────────────▶ │ 中间层：D cycle │ ──────────▶ │ 输出层：单通道   │
  └────────┘                                └────────────────┘             └──────────────────┘
      ▲                                                                             │
      └───────────────── 每完成 1 个 Data，立刻返还 1 个 Credit ─────────────────────┘
```

模型要回答的问题：在给定 Credit 数量、包大小、中间层固定延迟和每个 Data 的输出时长时，各 packet 何时发送、何时到达、何时输出完成，以及总完成时间。

本文档只定义核心行为，不涉及异常处理、超时、重传、丢包补偿或性能优化。

## 2. 术语与配置参数

| 名称 | 记号 / 标识 | 含义 | 约束 |
|---|---|---|---|
| Data | `Data(packet_id, data_index)` | 输出的最小数据单元，每个 Data 消耗 1 个 Credit | 顺序由所属 packet 决定 |
| Packet | `Packet(packet_id, data_ids)` | 一次发送的整包，包含若干个有序 Data；包大小 `n = len(data_ids)` | `packet_id` 唯一，`n >= 1` |
| 初始 Credit | `initial_credits = C0` | 系统开始时发送端可用的 Credit 总数 | 正整数，且 `C0 >= 所有 packet 的最大 n` |
| Packet 序列 | `packets` | 按顺序交给发送端的 packet 列表 | 在 `t = 0` 前确定，后续不在仿真中新增 |
| 中间层延迟 | `link_delay_cycles = D` | 整个 packet 在中间层停留的固定时长 | 非负整数，单位 cycle |
| Data 输出时长 | `data_service_cycles = S` | 每个 Data 在输出层占用的固定时长 | 正整数，单位 cycle |
| 输入 FIFO 容量 | `sender_middle_fifo_capacity = Cin` | Sender→MiddleLayer 的 `simpy.Store` 最多同时保存的条目数 | 取 `-1` 或正整数；`-1` 表示无上限；典型值 `-1` |
| 输出 FIFO 容量 | `middle_output_fifo_capacity = Cout` | MiddleLayer→OutputLayer 的 `simpy.Store` 最多同时保存的条目数 | 取 `-1` 或正整数；`-1` 表示无上限；典型值 `2` |

Credit 是一个共享计数池，不绑定到特定 packet、Data 或输出通道。每个尚未输出完成的已发送 Data 占用 1 个 Credit。

`C0 >= 最大包大小` 是配置前提，不是运行时校验分支。若配置不满足该条件，模型可能一直等待，本文档不规定其错误处理。

`Cin` 和 `Cout` 的语义是 Store 槽位数：只计算已成功写入该 Store、尚未被消费者 `get()` 取走的条目。容量为 `-1` 时模型语义为无上限；实现中映射为 `simpy.Store(capacity=float("inf"))`，不把 `-1` 直接交给 SimPy。正整数容量下，满队列不丢包、不改序，`put` 保持等待直到 `get()` 腾出槽位。

## 3. 核心行为

### 3.1 发送端

1. 所有 packet 从 `t = 0` 起按 `packets` 中的顺序在发送端排队，队头的 packet 先处理。
2. 发送端必须按顺序处理 packet，不能越过一个 Credit 不足的队头 packet 去发送后面的小 packet。
3. 设队头 packet 有 `n` 个 Data。仅当当前可用 Credit 数 `credits >= n` 时，发送端才能发送该 packet。
4. 发送提交是零时长动作：在同一时刻先扣减 `credits -= n`，把该包的发送时刻记为 `send_cycle = t`，并构造带该时间戳的 `TimedPacket` 向输入 FIFO 提交 `put`。若 FIFO 有空位，条目在同一 cycle 被接受；若已满，`put` 保持等待，此时 Credit 已扣减且 `send_cycle` 仍为 `t`，不会顺延到实际入队 cycle。
5. 每个 cycle 发送端最多提交 1 个 packet。提交后必须等本次 `put` 被接受，再等到下一个 cycle，才能提交下一包；即使 Credit 仍足够，也不能在当前 cycle 提交第二个包。
6. 若 Credit 不足，发送端等待 Data 输出完成并返还 Credit。返还发生在哪个 cycle，就重新判断：若该 cycle 尚未发送过 packet，可在该 cycle 发送队头 packet；若该 cycle 的发送名额已用，则等到下一个 cycle。
7. 发送端不按在途数量另设窗口，也不等待前一个 packet 完成输出；但它受输入 FIFO 容量背压。在遵守每 cycle 至多提交 1 个 packet 的节拍前提下，Credit 与 packet 顺序决定发送准入，`Cin` 决定提交后能否立即进入 FIFO；`Cin = -1` 时没有容量背压。满队列的细节见第 3.4 节。
8. 一个 packet 的 `n` 个 Credit 在发送时一次性扣减；之后每完成该 packet 的一个 Data，才逐个返还一个 Credit，而不是在 packet 发送完或整包到达时一次性返还。

### 3.2 中间层

1. 每个已提交的 packet 作为一个整体进入中间层。输入 FIFO 接受该条目后，MiddleLayer 才能取走它；若输出 FIFO 有空位，最早可在 `send_cycle + D` 这个 cycle 成功写入输出 FIFO，即到达输出层。
2. `D` 对所有 packet 固定；延迟作用于整个 packet，不按 Data 分别计时。
3. 中间层不改变 packet 的内部 Data 顺序，不合并、不拆分、不乱序。
4. 中间层允许同时容纳多个在途 packet，但每个 cycle 最多成功向输出 FIFO 写入 1 个 packet，且按输入顺序发送。Sender 与 MiddleLayer 可以在同一个 cycle 各完成一次写出动作，但同一层不能在同一 cycle 完成第二次。输出 FIFO 满时，MiddleLayer 的 `put` 等待槽位，期间不能取下一个输入条目。
5. 中间层为自身维护发送节拍：设上一次成功向输出 FIFO 写入的 cycle 为 `m`，下一次允许发送的 cycle 就是 `m + 1`；首次允许发送的 cycle 为 0。对从输入 FIFO 取到的当前条目，计划发送 cycle 为 `max(send_cycle + D, 下一个可发送 cycle)`。到计划 cycle 且输出 FIFO 有空位时，它在同一 cycle 成功写入并记到达；若输出 FIFO 已满，`put` 保持等待，直到 OutputLayer 的 `get()` 腾出槽位，成功写入的实际 cycle 才记作到达，并据此把下一次允许发送的 cycle 设为该实际 cycle + 1。尚未轮到的后续 packet 留在输入 FIFO；尚未被输入 FIFO 接受的条目留在 Sender 侧，见第 3.4 节。
6. Sender 每 cycle 最多提交 1 个 packet，且要等上一次 `put` 被接受后的下一 cycle 才提交下一包，因此各 `send_cycle` 两两不同且至少相差 1；按发送顺序接受的条目也保持这个顺序。当输入条目在计划时刻前已可被 MiddleLayer 取到、且输出 FIFO 在计划 cycle 有空位时，发送节拍使各 `send_cycle + D` 两两至少相差 1，MiddleLayer 自身节拍不会额外顺延，到达 cycle 等于 `send_cycle + D`。当输入 FIFO 入队延迟或输出 FIFO 满造成的背压使条目错过计划时刻时，到达 cycle 晚于 `send_cycle + D`；正常模型始终有 `arrival_cycle >= send_cycle + D`，背压解除前不会早到或丢失。
7. 成功到达并进入输出 FIFO 后，packet 内的 Data 才参与输出顺序。未被接受的 `put` 请求不算已进入 FIFO，也不产生到达记录。

### 3.3 输出层

1. 输出层只有一个服务通道，同一时刻只输出一个 Data，不同 Data 不并行输出。
2. 已成功写入输出 FIFO 的 packet 按写入顺序排队。MiddleLayer 已保证每个 cycle 至多写入 1 个 packet，且 FIFO 中最多有 `Cout` 个等待取走的条目；对 FIFO 中排队的多个 packet，输出层先处理队头 packet 的 Data，再处理后一个 packet。输出层 `get()` 取走队头条目时立即腾出一个 Store 槽位；当前正在输出、已被取走的 packet 不再计入 `Cout`。
3. 输出 packet 时，其内部 Data 按 `data_index` 顺序输出。只有当前 packet 的全部 Data 输出完成后，才能开始下一个 packet 的第一个 Data；不同 packet 的 Data 不交错输出。
4. 输出层空闲且有待输出 Data 时，在 Data 可开始的最早 cycle 立即开始输出。一个从 cycle `a` 开始的 Data 占用区间 `[a, a + S)`，在 cycle `a + S` 完成。
5. 每当一个 Data 输出完成，立即在完成 cycle 返还 1 个 Credit。该 Credit 在该 cycle 就可用，不需要等到下一个 cycle。
6. 在一个 Data 完成的同一 cycle，如果还有下一个 Data 可输出，就立即开始下一个 Data，中间不插入空闲 cycle。
7. 每个 Data 在其输出完成时恰好触发 1 次 Credit 返还。

### 3.4 FIFO 容量与背压

两个 FIFO 都使用有界 `simpy.Store` 语义：容量是同时留在 Store 中、已接受但尚未被取走的条目数。无界 `-1` 只取消这个数量限制，不改变等待、FIFO 顺序或节拍。容量不统计正在被消费者本地处理的条目，也不自动等同于端到端未完成包数。

| Store | 条目 | 生产者写入 | 消费者取走 | 容量满时的行为 |
|---|---|---|---|---|
| `sender_middle_fifo` | `TimedPacket(packet, send_cycle)` | Sender `put`；容量 `Cin` | MiddleLayer `get()` 取当前条目，立即腾出槽位 | Sender 的 `put` 等待；它已经完成本次 Credit 扣减和发送记录，但不能继续提交下一包，直到条目被接受并再等一个 cycle |
| `middle_output_fifo` | 原始 `Packet` | MiddleLayer `put`；容量 `Cout` | OutputLayer 准备开始一个 packet 时 `get()`，立即腾出槽位 | MiddleLayer 的 `put` 等待；它持有已取出的当前条目，不再取输入 FIFO 的下一条目，也不记到达 |

容量相关的可见规则如下：

1. **输入 FIFO 背压。** `Cin` 满时，Sender 在 `sender_middle_fifo.put` 挂起。该包的 `send_cycle` 是扣 Credit 的 cycle，保持不变；Credit 不退回，`sends` 已有这条记录。MiddleLayer 的 `get()` 使本次 `put` 成功后，该条目以原时间戳进入 FIFO；Sender 等到下一 cycle 才可提交下一包。因此输入容量可以推迟后续包的发送，也可以使本应较早到达的条目因入队太晚而晚于 `send_cycle + D` 到达。`Cin = -1` 时 `put` 总立即成功，没有这一等待。
2. **输出 FIFO 背压。** `Cout` 满时，MiddleLayer 只能在 `middle_output_fifo.put` 挂起；只有成功写入后才记 `arrival_cycle`，且该值是实际成功的 cycle。下一次允许 MiddleLayer 发送的 cycle 由这个实际到达 cycle 决定。OutputLayer 在完成上一个 packet 并准备取下一个 packet 时执行 `get()`，移除队头条目并立即释放一个槽位；等待中的 `put` 可以在同一个 cycle 获得该槽位并记到达。因此有限 `Cout` 可使 `arrival_cycle` 大于 `send_cycle + D`，但不会超过实际写入的 cycle。
3. **典型配置。** `Cin = -1`、`Cout = 2` 时，Sender 只受 Credit、顺序和发送节拍限制；输出 FIFO 最多同时保存两个已经成功写入、等待 OutputLayer 取走的 packet。第三个到达会等待槽位。正在输出通道上处理的 packet 已被取走，不计入这两个槽位；MiddleLayer 被阻塞时持有的下一个 packet 也尚未计入容量。
4. **无丢包、无轮询。** 满队列只挂起生产者，由消费者的 `get()` 以 Store 事件唤醒等待中的 `put`，不丢包、不覆盖、不乱序，不通过 `timeout` 轮询槽位。每个 FIFO 只有一个生产者，不需要定义多个等待写入者之间的仲裁。

## 4. 同一 cycle 内的事件顺序

为避免“Credit 刚好在同一 cycle 返还”“延迟为零”和每层每 cycle 发送数量等情况产生歧义，对每个整数 cycle `t >= 0` 按以下顺序处理一个周期：

1. **输出完成**：完成结束时刻为 `t` 的 Data，将对应 Data 标记为已完成，并立即 `credits += 1`。
2. **发送端提交**：若本 cycle 发送端有发送资格，且当前队头 packet 满足 `credits >= n`，则扣减 `n` 个 Credit，记录 `send_cycle = t`，并向输入 FIFO 提交带时间戳的条目。每个 cycle 至多提交这一步的 1 个 packet，提交本身不推进时间。输入 FIFO 有空位时条目在 cycle `t` 被接受；若满，则 `put` 等待，条目尚未进入输入 FIFO，但 Credit 已扣并保留 `send_cycle = t`。
3. **中间层发送**：按发送顺序检查输入 FIFO 的队头条目。若其计划发送 cycle 已到且本 cycle 名额可用，输出 FIFO 也有空位，则成功写入至多 1 个，并以 cycle `t` 记录到达。计划发送 cycle 按第 3.2 节计算，首次为 `send_cycle + D`，之后还要满足比上一次中间层成功写入至少晚 1 个 cycle。若输出 FIFO 已满，本次 `put` 等待，不记到达，也不尝试第二个。`D = 0`、名额可用且输出 FIFO 有空位时，步骤 2 刚提交的队头 packet 可在本步骤同 cycle 成功写入输出 FIFO。
4. **开始输出**：若输出 FIFO 非空且输出层空闲、准备开始下一个 packet，则 `get()` 取出队头 packet 并立即释放一个输出 FIFO 槽位，随后在 cycle `t` 开始它的第一个 Data；包内后续 Data 在完成 cycle 连续开始。若输出 FIFO 已满、MiddleLayer 有等待中的 `put`，步骤 4 的 `get()` 释放槽位后，该 `put` 可在同一个 cycle `t` 成功写入并记到达为 `t`；每层每 cycle 至多一次的限制不变。

`t = 0` 时步骤 1 无动作，直接执行步骤 2、3、4。输出层只在步骤 4 取包和开始 Data；一个 Data 从步骤 4 的 `t` 开始输出，则在 cycle `t + S` 的步骤 1 完成并返还 Credit。

步骤 3 的 MiddleLayer `get()` 从输入 FIFO 移除条目时同样立即释放一个槽位；Sender 在 `put` 上等待的条目可在这个 cycle 被接受，随后 Sender 仍须等到下一 cycle 才能提交下一包。`put` 成功只释放生产者进程，不会在同一 cycle 追加第二次提交或第二次到达。

## 5. 模型输出与不变量

### 5.1 可观察结果

一次仿真至少应提供以下信息，具体 Python 数据类或字典结构在实现时确定：

| 结果项 | 内容 |
|---|---|
| `sends` | 每个已发送 packet 的 `packet_id` 与 `send_cycle` |
| `arrivals` | 每个已到达 packet 的 `packet_id` 与到达 cycle |
| `data_outputs` | 每个 Data 的 `packet_id`、`data_index`、`start_cycle`、`end_cycle` |
| `initial_credits` / `final_credits` | 初始与仿真结束时的 Credit 数 |
| `makespan` | 最后一个 Data 的完成 cycle；所有 packet 都已输出完成时仿真结束 |

### 5.2 必须始终满足的不变量

1. Credit 余额始终满足 `0 <= credits <= C0`。
2. Credit 守恒：任意 cycle 的全部步骤完成后，`credits + 已发送但尚未输出完成的 Data 数 = C0`。
3. 发送条件：packet 发送前的 `credits >= n`；发送后 `credits` 恰好减少 `n`。
4. 中间层延迟与背压：正常模型中每个 packet 的到达 cycle 满足 `arrival_cycle >= send_cycle + D`；在输入 FIFO 未延迟该条目、且输出 FIFO 在计划 cycle `send_cycle + D` 有空位时取等号。有限容量造成的等待只使到达更晚，不能使到达早于 `send_cycle + D`，也不能无限期停留在 `put` 而不记到达。
5. 发送节拍：同一 cycle 最多有 1 个 packet 被发送端发送，`sends` 中的 `send_cycle` 两两不同；同一 cycle 最多有 1 个 packet 从中间层到达输出 FIFO，`arrivals` 中的 `arrival_cycle` 两两不同。
6. 输出顺序：Data 的开始与完成顺序，等于 packet 输入顺序与包内 `data_index` 顺序拼接后的顺序。
7. 串行输出：相邻 Data 的输出区间不重叠；除等待 Data 到达外，前一个 Data 完成的同一 cycle 立即开始下一个 Data。
8. 返回时机：每个 Data 完成的同一 cycle，`credits` 恰好增加 1，且该 Credit 立即计入可用余额；若发送端正在等待 Credit 且该 cycle 尚未提交 packet，则可立即提交队头 packet，否则受每 cycle 至多 1 个 packet 的节拍或输入 FIFO 容量背压限制。
9. 正常完成：配置前提满足时，所有 packet 最终都被发送并完成输出，仿真结束时 `final_credits = C0`。
10. 容量约束：任一时刻，每个 Store 中已接受但尚未被 `get()` 取走的条目数不超过其正整数容量；`-1` 不设此上限。到达记录只会在输出 FIFO 的 `put` 成功后产生。

## 6. 计算示例

配置：

- `C0 = 3`
- `D = 2`
- `S = 2`
- `packets = [P0(2 个 Data), P1(3 个 Data), P2(1 个 Data)]`
- `sender_middle_fifo_capacity = -1`
- `middle_output_fifo_capacity = 2`

本例采用典型容量配置。输出 FIFO 同时等待取走的条目数不超过 1，容量 2 不构成额外等待，因此下表和结果保持不变。

关键过程如下。表中“发送端发送”发生在步骤 2，“完成”发生在步骤 1，中间层写出、到达并开始输出发生在步骤 3、4；只列出发生事件的 cycle。

| Cycle | 完成的 Data 与 Credit 返还 | 发送端动作（发送后余额） | 到达与开始输出 | 本 cycle 结束余额 |
|---:|---|---|---|---:|
| 0 | 无 | 发送 P0（`3 -> 1`）；P1 需要 3，等待 | 无 | 1 |
| 2 | 无 | 无 | P0 到达，开始 P0.D0 | 1 |
| 4 | P0.D0 完成，`1 -> 2` | 无，仍不足 3 | 开始 P0.D1 | 2 |
| 6 | P0.D1 完成，`2 -> 3`；P0 输出完成 | 发送 P1（`3 -> 0`） | 无，输出层空闲 | 0 |
| 8 | 无 | 无 | P1 到达，开始 P1.D0 | 0 |
| 10 | P1.D0 完成，`0 -> 1` | P2 需要 1，立即发送（`1 -> 0`） | 开始 P1.D1 | 0 |
| 12 | P1.D1 完成，`0 -> 1` | 无 | 开始 P1.D2；P2 到达并排队 | 1 |
| 14 | P1.D2 完成，`1 -> 2`；P1 输出完成 | 无 | P2 到达队列的队头，开始 P2.D0 | 2 |
| 16 | P2.D0 完成，`2 -> 3`；P2 输出完成 | 无 | 无，仿真结束 | 3 |

注：上表 cycle 10 的余额变化为 `0 -> 1 -> 0`：先由 P1.D0 完成返还 1 个 Credit，随后同一 cycle 被 P2 使用。cycle 16 的完成返还使余额从 2 变为 3。

由表可得：

- P0、P1、P2 的发送 cycle 分别为 0、6、10；到达 cycle 分别为 2、8、12。
- Data 输出区间依次为：
  - P0.D0 `[2, 4)`，P0.D1 `[4, 6)`；
  - P1.D0 `[8, 10)`，P1.D1 `[10, 12)`，P1.D2 `[12, 14)`；
  - P2.D0 `[14, 16)`。
- `makespan = 16`，`final_credits = 3`。

该例同时覆盖：Credit 不足时按队头阻塞、Credit 在同一 cycle 立刻复用、整包到达后按 Data 串行输出、后到达的 packet 排队等待。P0、P1、P2 分处 cycle 0、6、10 发送，也满足每个 cycle 发送端至多发送 1 个 packet。

## 7. 验收标准

核心实现至少通过以下行为验证：

1. **单包直通**：`C0 = 2`、`D = 3`、`S = 2`、`packets = [P0(2)]` 时，P0 在 cycle 0 发送、cycle 3 到达，两个 Data 的输出区间为 `[3, 5)`、`[5, 7)`，`makespan = 7`。
2. **发送端每 cycle 至多 1 个 packet**：`C0 = 4`、`D = 1`、`S = 1`、`packets = [P0(1), P1(2), P2(1)]` 时，三个 packet 分别在 cycle 0、1、2 发送（发送后 Credit 依次为 3、1、1；cycle 2 先由 P0.D0 完成返还 1，再发送 P2），分别在 cycle 1、2、3 到达；Data 输出区间依次为 `[1,2)`、`[2,3)`、`[3,4)`、`[4,5)`，输出完成 cycle 依次为 2、3、4、5，`makespan = 5`，最终 Credit 为 4。
3. **计算示例**：第 6 节的发送、到达、输出区间、完成 cycle、`makespan` 与 Credit 余额全部一致。
4. **不变量**：上述每个场景中，第 5.2 节的不变量在所有 cycle 成立。
5. **MiddleLayer 自身节拍**：绕过 Sender，直接向中间层连续投入两条具有相同 `send_cycle`、相同到期时刻的条目时，MiddleLayer 在第一个可用 cycle 只发送第一条，第二条顺延到下一个 cycle；正常经 Sender 输入时，该限制因发送周期两两不同而自然满足。
6. **输出 FIFO 容量 2 绑定**：`packets = [P0(1), P1(1), P2(1), P3(1)]`、`C0 = 4`、`D = 0`、`S = 5`、`Cin = -1`、`Cout = 2` 时，发送 cycle 为 0、1、2、3；P0、P1、P2 到达 cycle 为 0、1、2，P3 因 FIFO 已满等到 P0 输出完成、OutputLayer 取走 P1 的 cycle 5 才成功写入，到达 cycle 为 5。Data 输出区间为 `[0,5)`、`[5,10)`、`[10,15)`、`[15,20)`，`makespan = 20`，最终 Credit 为 4。若改为 `Cout = -1`，P3 在 cycle 3 到达，但输出区间和 `makespan` 不变。
7. **输入 FIFO 容量 1 反压**：`packets = [P0(1), P1(1), P2(1), P3(1)]`、`C0 = 4`、`D = 5`、`S = 1`、`Cin = 1`、`Cout = -1` 时，发送 cycle 为 0、1、2、6；P2 的 `put` 在 cycle 2 因 FIFO 满等待，MiddleLayer 在 cycle 5 取走 P1 后它才被接受。Sender 随后等到 cycle 6 才提交 P3。到达 cycle 为 5、6、7、11；输出区间为 `[5,6)`、`[6,7)`、`[7,8)`、`[11,12)`，`makespan = 12`，最终 Credit 为 4。若改为 `Cin = -1`，发送 cycle 为 0、1、2、3，到达 cycle 为 5、6、7、8，`makespan = 9`。

## 8. 关键决策与范围外事项

### 8.1 关键决策与依据

| 决策 | 结论 | 理由 |
|---|---|---|
| 发送端发送节拍 | 每个 cycle 最多提交 1 个 packet；发送受 Credit、packet 顺序和该节拍限制，不等待已在途 packet 完成；FIFO 满时 `put` 可阻塞后续提交 | 用户确认“仅受 Credit 限制”，并在评审中补充每个 cycle 至多发送一个 Packet；后续增加 Store 容量作为可配置背压 |
| Credit 同 cycle 复用 | Data 完成返还的 Credit 在该 cycle 立即可用；Sender 若该 cycle 尚未发送，可立即发送队头 packet，已发送则等下一个 cycle | 保留“返还时立刻的”语义，同时不与每 cycle 至多 1 个 packet 的节拍冲突 |
| 待发送 packet 的来源 | 所有 packet 在 `t = 0` 前已按序就绪，不定义额外的到达间隔 | 核心模型只关注 Credit 导致的等待，不引入外部队列节奏 |
| 中间层 | 对整包施加统一固定延迟 `D`，按输入顺序转发，多包可在途；每个 cycle 最多成功向输出 FIFO 写入 1 个 packet，并显式维护上一写入 cycle；输出 FIFO 满时等待槽位，实际成功写入 cycle 才记到达 | 按需求“将整个包固定延迟若干个 cycle 输出”；用户评审补充中间层每 cycle 至多发送一个 Packet，并增加 Store 容量模拟 outstanding 限制 |
| 输出层并发 | 单通道串行，按包到达顺序、包内 Data 顺序逐个输出 | 用户确认“单通道串行” |
| 输出服务时长 | 所有 Data 共用固定的 `S` 个 cycle | 满足“每个 Data 输出需要持续若干个 cycle”，不扩展为逐 Data 可变配置 |
| Credit 返还 | Data 完成的同一 cycle 立即返还并可用于发送 | 按需求“Credit 的返还时立刻的” |
| Store 容量与 outstanding | `sender_middle_fifo_capacity`、`middle_output_fifo_capacity` 独立配置；`-1` 表示无上限，正整数限制各自 Store 同时驻留的条目数；典型为 `-1` 和 `2` | 用 SimPy Store 原生容量表达背压；只统计 Store 内等待条目，不把已取走的处理中条目算入槽位 |

### 8.2 明确不做

- 非法配置、非法 packet、空包或 `C0 < 最大包大小` 的错误提示与异常处理。
- 非法的 Store 容量值（只接受 `-1` 或正整数）、容量为 0 的会合语义、运行时动态调整容量，以及丢包或覆盖满队列。
- 丢包、超时、重传、乱序恢复、Credit 泄漏修复、动态增减 Credit。
- 多发送端、多输出通道、输出并行、优先级、抢占、信用预留或按 Data 类型的专用 Credit。
- 逐 packet 或逐 Data 不同的延迟 / 输出时长、随机延迟、随机抖动。
- 真实硬件时序、信号级握手、吞吐优化或界面展示。
