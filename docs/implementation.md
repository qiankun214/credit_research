# Credit 流控 SimPy 模型实现设计

- 版本：0.5
- 日期：2026-12-19
- 对应规格：[spec.md](E:/credit_reserach/docs/spec.md)（版本 0.3）
- 状态：实现设计，待评审；本文不包含模型实现代码

> v0.5 调整：仅增强可读性，在总体架构、模块组织、Sender、MiddleLayer 与 OutputLayer 章节增加结构图、时序图和状态图；不改变 v0.4 的模型语义、配置、字段或验收结果。
>
> v0.4 调整：两个 `simpy.Store` 的容量可配置，用于模拟 outstanding 缓冲限制。`sender_middle_fifo_capacity` 与 `middle_output_fifo_capacity` 取 `-1` 表示无上限，取正整数表示 Store 可同时保存的条目数；典型配置为 `-1` 与 `2`。满队列使生产者的 `put` 等待，输入容量可背压 Sender，输出容量可使 MiddleLayer 的到达晚于 `send_cycle + D`。
>
> v0.3 调整：按评审意见，每个 cycle Sender 最多发送 1 个 Packet，MiddleLayer 最多向输出 FIFO 发送 1 个 Packet。Sender 每次发送成功后，若还有后续 packet，须等到下一个 cycle 才能再次发送；MiddleLayer 显式维护下一可发送 cycle，保证自身每 cycle 至多发送 1 个 Packet。
>
> v0.2 调整：在发送端→中间层、中间层→输出层之间显式使用 FIFO。MiddleLayer 从第一个 FIFO 取出带发送时间戳的条目，按 `send_cycle + D` 计算并等待输出时刻，再把原始 Packet 写入第二个 FIFO。

## 1. 实现目标与原则

实现范围是规格文档第 2–5 节定义的核心行为：发送端按 Credit 准入、中间层整包固定延迟、输出层单通道串行输出，以及结果记录。运行环境为 `E:\credit_reserach\.venv` 中的 Python 3.12.10 和 SimPy 4.1.2。

实现遵循三条原则：

1. **只用事件驱动。** Credit 的申请与返还由 `simpy.Container` 的 get/put 事件表达，发送端等待下一 cycle 的发送资格、中间层等待可发送时刻、输出层占用通道均由 `simpy.Environment.timeout` 表达，FIFO 满时的等待由 `simpy.Store` 的 put/get 事件表达；不轮询余额或队列槽位，不忙等，不用 `for cycle in ...` 自建周期循环。
2. **职责按层隔离。** 发送端在每 cycle 至多发送 1 个 packet 的约束下决定何时发出整包；中间层在每 cycle 至多发送 1 个 packet 的约束下，根据发送时间戳决定何时转入输出 FIFO；输出层决定何时取包、占用通道以及返还 Credit。三者共享环境，只通过两个有界 FIFO 和 Credit 事件协作，不读取对方的内部状态。
3. **日志与调度分离。** `SimulationRecorder` 只被动追加事实记录，不参与调度、不计算余额。`SimulationResult` 在仿真结束后由记录一次性生成。

## 2. 总体架构

### 2.1 运行时对象与关系

```mermaid
flowchart LR
    S["Sender<br/>_send_all<br/>每cycle至多1包"]
    Q1["sender_middle_fifo<br/>FIFO：simpy.Store<br/>条目 TimedPacket<br/>容量：Cin"]
    M["MiddleLayer<br/>_forward，唯一转发进程<br/>每cycle至多1包"]
    Q2["middle_output_fifo<br/>FIFO：simpy.Store<br/>条目 Packet，容量 Cout"]
    O["OutputLayer<br/>_consume，唯一消费者"]
    C["CreditPool<br/>包装 simpy.Container"]
    R["SimulationRecorder"]

    S -->|"put(TimedPacket(packet, send_cycle=t_send))"| Q1
    Q1 -->|"get()"| M
    M -->|"到期且有空位时 put(packet)，实际成功记 t_out"| Q2
    Q2 -->|"get()"| O
    O -->|"release(1)，每个 Data 完成"| C
    C -->|"get(n)，余额足够时成功"| S
    S -. "record_send(t_send)" .-> R
    M -. "record_arrival(t_out)" .-> R
    O -. "record_data_output" .-> R
```

`CreditSimulation` 是组装入口：它创建环境、两个上述有界 FIFO 和三层对象，连接好依赖后启动进程并运行环境。图中 `sender_middle_fifo` 只承载带发送时间戳的 `TimedPacket`，`middle_output_fifo` 只承载已解包的原始 `Packet`。`Sender`、`MiddleLayer`、`OutputLayer` 分别对应规格中的发送端、中间层和输出层。两层各自执行每 cycle 至多 1 个 packet 的节拍限制：Sender 的两个发送记录不能落在同一 cycle；MiddleLayer 的两个到达记录也不能落在同一 cycle。`Cin`、`Cout` 为 `-1` 时 Store 无容量上限；为正整数时，两个 Store 的已驻留条目数分别不超过 `Cin`、`Cout`。

### 2.2 分层职责

| 对象 | 核心职责 | 不承担 |
|---|---|---|
| `Sender` | 每个 cycle 至多提交 1 个 packet；按 packet 顺序申请 Credit，成功后记录发送时刻并向 `sender_middle_fifo` 提交 `TimedPacket`；输入 FIFO 满时挂起在 `put`，被接受后再等下一个 cycle 才可提交下一包；Credit 不足时挂起在 `acquire` | 不等待输出完成；不在同一 cycle 提交第二个 packet；不计算到达和完成时间；不越过队头发送；不自行轮询 FIFO 槽位 |
| `MiddleLayer` | 单进程按 FIFO 顺序取条目，以 `send_cycle + D` 和自身下一可发送 cycle 计算计划时刻；有空位时把原始 Packet 成功写入 `middle_output_fifo` 并以实际成功 cycle 记到达；每个 cycle 至多成功写入 1 个 packet | 不检查 Credit；不处理 Data；不为每个 packet 创建进程；不在同一 cycle 成功写入第二个 packet；不调整 FIFO 顺序；不把尚未成功的 `put` 记为到达 |
| `OutputLayer` | 唯一消费者在准备开始 packet 时从 `middle_output_fifo` 取原始 Packet，取走立即释放槽位；包内逐个 Data 占用通道 `S`，记录完成并返还 1 个 Credit | 不判断 Credit 是否足够；不处理发送时间戳和中间层延迟；不并行输出；正在输出的 packet 不占 FIFO 槽位 |
| `CreditPool` | 包装 `simpy.Container`，提供共享余额和原子的 acquire/release 事件 | 不绑定 packet 或 Data；不决定谁可以发送 |
| `SimulationRecorder` | 追加发送、到达、Data 输出记录；结束时冻结为结果对象 | 不读取 Credit、不触发事件、不推进时间 |
| `CreditSimulation` | 每次 `run()` 创建新环境、Credit 池、两个按配置设定容量的 FIFO 和三层对象，依次启动输出、中间、发送进程，执行 `env.run()`，返回结果 | 不包含任一层的调度算法；只负责把 `-1` 映射为 SimPy 的无上限容量 |

### 2.3 一次运行的组装过程

`CreditSimulation(config).run()` 执行以下步骤：

1. 由 `config.packet_sizes` 按顺序生成 `Packet(packet_id, data_count)`，创建 `Environment`、`SimulationRecorder`、`CreditPool`。再创建 `sender_middle_fifo = simpy.Store(env, capacity=Qin)` 与 `middle_output_fifo = simpy.Store(env, capacity=Qout)`，其中容量为 `-1` 时对应 `float("inf")`，否则为配置的正整数：`Qin = float("inf") if config.sender_middle_fifo_capacity == -1 else config.sender_middle_fifo_capacity`，`Qout` 同理。
2. 用同一环境构造 `OutputLayer`（注入 `middle_output_fifo`）、`MiddleLayer`（注入两个 FIFO）和 `Sender`（注入 `sender_middle_fifo`）。三个层都通过构造函数获得协作者，不使用模块级全局对象。
3. 依次调用 `OutputLayer.start()`、`MiddleLayer.start()`、`Sender.start()`：输出进程先停在空的 `middle_output_fifo.get()` 上，中间进程再停在空的 `sender_middle_fifo.get()` 上，最后发送进程在 `t = 0` 开始执行。
4. 调用 `env.run()`，一直执行到事件队列为空。
5. 读取 `credits.available` 和 `int(env.now)`，连同记录器中的三组事件生成 `SimulationResult`。

所有配置有效且 packet 均完成时，最后一个 Data 完成并返还 Credit 后，发送进程已经结束（最后一包成功入队后不再创建下一 cycle 的发送超时），中间层没有待写条目，两个 FIFO 都为空；输出进程停在空的 `middle_output_fifo.get()` 上，中间进程停在空的 `sender_middle_fifo.get()` 上，事件队列中不再有可执行事件，因此 `env.run()` 在最后一个完成 cycle 返回。此时 `env.now` 就是 `makespan`，实现不额外引入停止事件或完成回调。

### 2.4 无容量背压时的端到端时序

下图以单个 packet 的发送、到达和输出过程为主线，把三层与 CreditPool、两个 FIFO、记录器之间的协作串起来。后续 packet 可在其中穿插；图中消息编号只表示阅读顺序，不表示同一 cycle 的即时事件必须按编号先后发生。后续各时序图同理，均以 cycle 时刻和事件因果为准，不约束同一 cycle 内就绪进程的调度先后。图示假定 `Cin` 未阻塞 Sender 且 `Cout` 未阻塞 MiddleLayer，因此发送写入和中间层写入都在目标 cycle 立即成功；容量背压见第 7.2、8.2 节。

```mermaid
sequenceDiagram
    autonumber
    participant S as Sender
    participant C as CreditPool
    participant R as SimulationRecorder
    participant Q1 as sender_middle_fifo
    participant M as MiddleLayer
    participant Q2 as middle_output_fifo
    participant O as OutputLayer

    S->>C: get(n) 申请 n 个 Credit
    Note over S,C: 余额足够：同一 cycle 成功并扣减 n<br/>余额不足：Sender 挂起，等 Data 完成后 release(1)
    Note over S: t_send = int(env.now)
    S->>R: record_send(packet_id, t_send)
    S->>Q1: put(TimedPacket(packet, t_send))
    Note over Q1,M: 未满：put 立即成功；Cin = -1 或未阻塞时无容量等待<br/>还有下一包时，Sender 等到 t_send + 1 才有下一次发送资格
    Q1-->>M: get() 取走条目并释放槽位
    Note over M: earliest_cycle = t_send + D<br/>eligible_cycle = max(earliest_cycle, next_middle_send_cycle)
    M->>M: timeout(max(0, eligible_cycle - env.now))
    M->>Q2: put(packet)
    Note over M,Q2: 有空位：put 立即成功，t_out = int(env.now)<br/>Cout 满：挂起到 OutputLayer 的 get() 释放槽位
    par put 成功后的同一 cycle
        M->>R: record_arrival(packet_id, t_out)
        M->>M: next_middle_send_cycle = t_out + 1
    and
        Q2-->>O: get() 返回 packet 并释放槽位
    end
    loop 包内每个 Data 按 data_index 顺序
        Note over O: start_cycle = int(env.now)<br/>timeout(S) 占用单通道
        O->>R: record_data_output(packet_id, data_index, start_cycle, end_cycle)
        O->>C: put(1) 返还 Credit
        C-->>S: 若 Sender 等待且余额足够，同一 cycle 唤醒
    end
```

读图时注意三处与正文对应的语义：Sender 先完成 Credit 扣减并记录发送，再把带 `t_send` 的条目交给第一个 FIFO；MiddleLayer 写入输出 FIFO 成功后才以 `t_out` 记录到达，并令自身下一允许发送 cycle 为 `t_out + 1`；OutputLayer 每个 Data 完成后先产生输出记录，再返还 1 个 Credit，若当前 packet 还有后续 Data，则在同一个完成 cycle 立即开始下一个 Data。`D = 0` 且两个 FIFO 都未阻塞时，发送、到达与首个 Data 开始均可在 `t_send` 发生。

## 3. 关键设计决策

| 决策 | 实现方式 | 原因与效果 |
|---|---|---|
| Credit 同步 | `CreditPool` 包装 `simpy.Container(capacity=C0, init=C0)`，发送端 `get(n)`，输出端每个 Data `put(1)` | `Container` 原子地更新余额并在操作发生时唤醒等待事件。相比轮询余额，不增加额外 cycle，天然满足“同一 cycle 返还、同一 cycle 可用”；返还的 Credit 能否立即用于发送，还取决于发送节拍或输入 FIFO 是否阻塞 Sender |
| 发送端每 cycle 至多 1 个 packet | Sender 申请 Credit 成功、记录发送并提交 1 个 packet 后，先等 `sender_middle_fifo.put` 成功；若还有后续 packet，再执行 `yield env.timeout(1)`，到下一 cycle 才重新申请下一包；最后一个 packet 入队后不等待 | 确保 `sends` 的 `send_cycle` 两两不同，每 cycle 最多 1 条发送记录。`Cin = -1` 时 `put` 立即成功；有限 `Cin` 满时 `put` 可跨多个 cycle 等待，已记录的 `send_cycle` 不重写，下一包最早在实际入队的下一 cycle。这个 `timeout(1)` 只表达发送节拍，不是等待输出完成 |
| Store 容量与背压 | `SimulationConfig` 为两个 Store 分别提供正整数容量或 `-1`；组装入口把 `-1` 映射为 `float("inf")` 并传给 `simpy.Store(capacity=...)` | 用 Store 原生容量模拟 outstanding 缓冲限制。满时生产者挂起在 `put`，消费者 `get` 后立即唤醒，不丢包、不轮询。容量只统计 Store 中等待条目，不含消费者已取走的当前条目 |
| 两个 FIFO 解耦 | 组装入口创建 `sender_middle_fifo`（`TimedPacket`、容量 `Cin`）和 `middle_output_fifo`（原始 `Packet`、容量 `Cout`）；默认采用典型容量 `-1`、`2` | `Store` 提供严格的入队/出队顺序、空队列等待和满队列背压；上下游只通过 FIFO 交互，不读取对方内部状态。无需再用 `Resource` 包装一层请求队列 |
| 中间层按时间戳与自身节拍发送 | 唯一 `_forward` 进程维护局部变量 `next_middle_send_cycle`（初值 0），对条目计算 `eligible_cycle = max(send_cycle + D, next_middle_send_cycle)`，等到该 cycle 后尝试 `yield middle_output_fifo.put(packet)`；只有成功后以 `t_out = int(env.now)` 记到达并设 `next_middle_send_cycle = t_out + 1` | 最早到达时刻从发送时刻计，不从出队时刻计；独立保证每 cycle 至多 1 个 Packet。容量无阻碍时 `t_out = send_cycle + D`；有限 `Cout` 满时 `put` 等待，到达记录为实际成功 cycle `t_out > send_cycle + D`。即使人工注入同拍到期条目，`next_middle_send_cycle` 也会把后续成功写入顺延到至少下一 cycle |
| 输出串行与槽位释放 | `middle_output_fifo` + 唯一的 `OutputLayer._consume` 进程；只在准备开始 packet 时 `get`，取走则立即释放槽位 | `Store` 提供 FIFO 和空队列等待；单消费者加包内循环保证单通道、包内顺序和不交错。输出繁忙时已到达的包在容量允许范围内留在 FIFO；容量满时背压 MiddleLayer。被取走正在输出的包不占容量 |
| 时间语义 | Sender 等待下一发送机会、MiddleLayer 等待可发送时刻、OutputLayer 占用通道时才使用 `timeout` 推进模拟时间；资源事件、FIFO 读写（含满队列唤醒）、进程创建和已经满足条件的操作都不推进时间 | 所有周期统一用 `int(env.now)` 读取。Sender 在入队成功后的下一 cycle 才恢复；MiddleLayer 等待 `eligible_cycle - int(env.now)` 的剩余量，不是重新等待完整 `D`，满队列时等到 `put` 真正成功。不手写阶段循环，同一 cycle 内的先后由 SimPy 的到期事件顺序和同步触发完成 |
| Packet 与时间戳表示 | 运行时 `Packet` 只保存 `packet_id` 和 `data_count`；第一个 FIFO 的条目是 `TimedPacket(packet, send_cycle)`，中间层到期时解包，只把原始 `Packet` 写入第二个 FIFO | 核心模型的 Data 没有独立负载或不同时长；发送时间戳是发送上下文，随条目在第一段传递，不修改不可变 Packet。`(packet_id, data_index)` 仍足以唯一标识每个 Data |
| 结果生成 | 各层只在事件真实发生时写 `SimulationRecorder`；`build_result` 返回冻结数据类 | 观察行为不改变调度，调用者拿到结果后不会回调修改仿真状态 |

## 4. 文件与模块组织

实现阶段拟创建如下结构，现有工作区尚未包含这些模块：

```text
credit_sim/
├── __init__.py       # 公共 API 导出
├── entities.py       # 配置、Packet、TimedPacket、事件记录、SimulationResult
├── credit.py         # CreditPool
├── sender.py         # Sender
├── middle.py         # MiddleLayer
├── output.py         # OutputLayer
└── simulation.py     # SimulationRecorder、CreditSimulation
tests/
└── test_credit_simulation.py
```

| 文件 | 主要内容 | 关键接口 | 依赖 |
|---|---|---|---|
| `__init__.py` | 汇总公共类型 | 导出 `SimulationConfig`、`CreditSimulation`、`SimulationResult` 及记录类型 | `entities.py`、`simulation.py` |
| `entities.py` | 不可变数据定义 | `Packet`、`TimedPacket`、`SimulationConfig`、`PacketSendRecord`、`PacketArrivalRecord`、`DataOutputRecord`、`SimulationResult` | 仅标准库 |
| `credit.py` | 共享 Credit 池 | `CreditPool.available`、`acquire`、`release` | `simpy` |
| `sender.py` | 发送端进程 | `Sender.start` | `simpy`，协作者由构造函数注入 |
| `middle.py` | 中间层按时间戳转发 | `MiddleLayer.start` | `simpy`，协作者由构造函数注入 |
| `output.py` | 输出层消费 | `OutputLayer.start` | `simpy` |
| `simulation.py` | 记录器、组装与启动 | `CreditSimulation.run` | 全部内部模块 |
| `tests/test_credit_simulation.py` | 验收场景、不变量、两段 FIFO 的容量背压以及 MiddleLayer 独立节拍测试 | 正常场景只通过公共 API；MiddleLayer 节拍测试可注入两条同拍到期的条目 | `credit_sim`，测试框架在实现时确定 |

依赖由 `CreditSimulation` 注入：`Sender` 只向 `sender_middle_fifo` 写 `TimedPacket`；`MiddleLayer` 从前一个 FIFO 读条目、向后一个 FIFO 写原始 `Packet`；`OutputLayer` 只从 `middle_output_fifo` 读包，并向 Credit 池 `release(1)`。环境、Credit 池和两个 FIFO 都由组装入口创建后注入；各层只调用这些对象产生事件，不自行创建共享的 SimPy 资源。

### 4.1 模块依赖结构

下图按计划文件划分展示公共入口、内部模块与验收测试的主要依赖。箭头从引用方指向被引用方。为突出生产代码的分工，图中省略各核心模块对 SimPy 的导入，以及 MiddleLayer 独立节拍测试对内部组件的直接引用；后者仍按第 12 节执行。

```mermaid
flowchart TB
    subgraph API["公共入口"]
        INIT["credit_sim/__init__.py<br/>汇总导出公共类型"]
    end
    subgraph CORE["核心模块 credit_sim/"]
        SIM["simulation.py<br/>CreditSimulation<br/>SimulationRecorder"]
        ENT["entities.py<br/>SimulationConfig、Packet、TimedPacket<br/>记录类型、SimulationResult"]
        CR["credit.py<br/>CreditPool"]
        SND["sender.py<br/>Sender"]
        MID["middle.py<br/>MiddleLayer"]
        OUT["output.py<br/>OutputLayer"]
    end
    subgraph TEST["验收测试"]
        TST["tests/test_credit_simulation.py"]
    end

    TST -->|正常场景只导入公共 API| INIT
    INIT --> SIM
    INIT --> ENT
    SIM --> ENT
    SIM --> CR
    SIM --> SND
    SIM --> MID
    SIM --> OUT
    SND --> ENT
    SND --> CR
    MID --> ENT
    OUT --> ENT
    OUT --> CR
```

图中 `simulation.py` 同时依赖三个层和公共数据定义，是唯一的组装者；`entities.py` 不反向依赖运行模块，`credit.py`、`sender.py`、`middle.py`、`output.py` 之间也不直接调用。这个依赖方向保证一次 `run()` 创建的环境、Credit 池、FIFO 和记录器只属于该次仿真。

## 5. 公共数据与入口

### 5.1 配置与 Packet

| 类型 | 定义 | 作用 | 约束与说明 |
|---|---|---|---|
| `Packet` | 冻结数据类，字段 `packet_id: int`、`data_count: int` | 运行时的整包标识和大小 | `data_count >= 1`；Data 以 `(packet_id, data_index)` 标识，`data_index` 取 `0` 到 `data_count - 1` |
| `TimedPacket` | 冻结数据类，字段 `packet: Packet`、`send_cycle: int` | `sender_middle_fifo` 的条目：把发送时刻随包交给中间层 | 只用于 Sender→MiddleLayer 的传递；`send_cycle` 是发送端成功申请 Credit 后的 `int(env.now)`，等于该包的 `PacketSendRecord.send_cycle`。有限 `Cin` 满时条目可晚些入队，但时间戳不重写；MiddleLayer 解包后只把 `packet` 写入 `middle_output_fifo` |
| `SimulationConfig` | 冻结数据类，字段 `packet_sizes: tuple[int, ...]`、`initial_credits: int`、`link_delay_cycles: int`、`data_service_cycles: int`、`sender_middle_fifo_capacity: int = -1`、`middle_output_fifo_capacity: int = 2` | 描述一次仿真的全部输入 | 前四项对应规格中的 `n`、`C0`、`D`、`S`；两个容量字段对应 `Cin`、`Cout`，取 `-1` 或正整数，默认值即典型配置 `-1` 和 `2`。`-1` 由组装入口映射为 `float("inf")`。配置前提由调用方保证，不增加校验分支 |

`packet_id` 由 `packet_sizes` 的枚举下标生成，从 0 开始。把 `data_ids` 映射为 `data_count` 不改变输出顺序：第 i 个 Data 的 `data_index` 就是 i。`TimedPacket` 是层间传递的时间上下文，不是新的业务 packet；`Packet` 本身不增加发送时间字段，发送前后的业务内容保持不变。

### 5.2 事件记录与结果

| 类型 | 字段 | 含义 | 产生时机与顺序 |
|---|---|---|---|
| `PacketSendRecord` | `packet_id: int`、`send_cycle: int` | 一个 packet 的发送时刻 | 发送端完成 Credit 扣减后追加；即使随后因输入 FIFO 满而等待 `put`，该记录也已在发送 cycle 产生且不重写；按发送顺序 |
| `PacketArrivalRecord` | `packet_id: int`、`arrival_cycle: int` | 一个 packet 成功写入输出 FIFO、到达输出层的时刻 | `yield middle_output_fifo.put(packet)` 成功后的 `int(env.now)` 追加；正常无背压时等于 `send_cycle + D`，有限 `Cout` 满时可更晚；按实际成功写入顺序 |
| `DataOutputRecord` | `packet_id: int`、`data_index: int`、`start_cycle: int`、`end_cycle: int` | 一个 Data 的占用区间 `[start_cycle, end_cycle)` | 该 Data 的 `timeout(S)` 结束时追加；按完成顺序，同时也就是输出顺序 |
| `SimulationResult` | `sends: tuple[PacketSendRecord, ...]`、`arrivals: tuple[PacketArrivalRecord, ...]`、`data_outputs: tuple[DataOutputRecord, ...]`、`initial_credits: int`、`final_credits: int`、`makespan: int` | 一次仿真的完整可观察结果 | 三个记录序列按发生顺序排列；`makespan` 为最后一个 Data 的结束 cycle |

所有 cycle 字段都是整数；各记录类型和 `SimulationResult` 均不可变。`SimulationResult` 的字段名与规格第 5.1 节一致。

### 5.3 公共调用方式

```python
class CreditSimulation:
    def __init__(self, config: SimulationConfig) -> None: ...

    def run(self) -> SimulationResult: ...
```

调用示例：

```python
config = SimulationConfig(
    packet_sizes=(2, 3, 1),
    initial_credits=3,
    link_delay_cycles=2,
    data_service_cycles=2,
    sender_middle_fifo_capacity=-1,
    middle_output_fifo_capacity=2,
)
result = CreditSimulation(config).run()
```

`__init__` 只保存配置；每次 `run()` 都新建环境、对象和记录器，各次调用互不影响。

## 6. CreditPool 实现

`CreditPool` 内部唯一状态是一个 `simpy.Container`，其 `capacity` 和 `level` 都初始化为 `C0`。余额只从容器读取，不在发送端或输出层另存一份计数。

| 接口 | 签名 | 职责 | 返回与副作用 |
|---|---|---|---|
| 构造 | `__init__(self, env: simpy.Environment, initial_credits: int) -> None` | 创建 `Container(env, capacity=initial_credits, init=initial_credits)` | 无返回值 |
| 余额 | `available`（只读属性，`int`） | 返回 `int(container.level)` | 无副作用；用于组装结束后的 `final_credits` |
| 申请 | `acquire(self, amount: int) -> simpy.Event` | 调用 `container.get(amount)` 并返回该事件 | 余额足够时事件已成功并原子扣除 `amount`；不足时事件保持等待，不改变余额 |
| 返还 | `release(self, amount: int = 1) -> simpy.Event` | 调用 `container.put(amount)` 并返回该事件 | 余额增加 `amount`；模型内每次只从输出层返还 1 |

调用者必须 `yield` 资源事件；`acquire`/`release` 本身只返回 SimPy 事件，不阻塞 Python 调用。发送端一次只挂起一个 `get(n)`，成功后才申请下一个包，因此不会出现“小包越过队头大包的 get”这种情况；队头阻塞直接由发送端的串行循环保证。

输出层只在某个已占用的 Data 完成后 `put(1)`。这个 Credit 正是该 Data 发送时已经扣掉的，所以容器一定有空间，`ContainerPut` 在该完成 cycle 立即成功，不会挂起。Credit 池不设置超时，不调用 `timeout(1)` 轮询。

## 7. Sender 实现

Credit 申请、队头阻塞和发送记录逻辑沿用前版，交给下一层的方式仍是向 `sender_middle_fifo` 写入带发送时间戳的条目。v0.3 增加每 cycle 最多发送 1 个 packet 的节拍限制；v0.4 中容量位于组装入口创建并注入的 `simpy.Store` 上，因此 Sender 的构造签名不变。若有限 `Cin` 已满，Sender 在 `put` 上挂起，已扣 Credit 和已记录的发送时间不变。

| 接口 | 签名 | 职责 | 结果 |
|---|---|---|---|
| 构造 | `__init__(self, env: simpy.Environment, packets: Sequence[Packet], credits: CreditPool, sender_middle_fifo: simpy.Store, recorder: SimulationRecorder) -> None` | 保存按发送顺序排列的 packet 序列、Credit 池、第一个 FIFO 和记录器 | 无返回值 |
| 启动 | `start(self) -> simpy.Process` | 调用 `env.process(self._send_all)` 并返回进程句柄 | 进程从当前时刻开始；组装入口在 `t = 0` 启动它 |
| 发送循环 | `_send_all(self) -> Generator[simpy.Event, None, None]` | 顺序处理所有 packet；申请 Credit、记录发送、向有界 FIFO 提交条目；这是发送端唯一调度逻辑 | 所有 packet 对应条目成功写入第一个 FIFO 后进程自然结束；满 FIFO 的 `put` 可在此挂起 |

`_send_all` 对每个 packet 依次执行以下步骤：

1. **申请 Credit。** `yield credits.acquire(packet.data_count)`。这一步可能立即成功，也可能让出发送进程。恢复时当前余额已扣除 `n`，并且 `env.now` 是 Credit 可用的那个 cycle。
2. **记录发送时刻。** 取 `send_cycle = int(env.now)`，调用 `recorder.record_send(packet.packet_id, send_cycle)`。这个整数随后原样写入 `TimedPacket`，不再重新读取时间；每个已发送 packet 恰好有一条发送记录。
3. **写入第一个 FIFO，必要时等待容量。** 构造 `TimedPacket(packet=packet, send_cycle=send_cycle)`，执行 `yield sender_middle_fifo.put(timed_packet)`。`Cin = -1` 或 FIFO 尚有空位时，put 在同一 cycle 立即成功，不推进时间，也不等待 MiddleLayer 取走或到期。有限容量已满时，put 事件保持等待；Sender 暂停，Credit 保持已扣减，`send_cycle` 保持原值。直到 MiddleLayer 的 `get()` 腾出槽位、Store 接受该条目，Sender 才从 `yield put` 恢复；本条目的时间戳不改成实际入队时刻。
4. **等待下一个发送 cycle。** `put` 成功后，若当前不是最后一个 packet，执行 `yield env.timeout(1)`，到入队成功后的下一个 cycle 才进入下一轮第 1 步。最后一个 packet 成功入队后不创建这个超时，进程直接结束。因此 `Cin = -1` 且发送发生在 `t` 时下一包最早 `t + 1`；有限 `Cin` 满使 put 延迟到 `t_enter` 时，下一包最早为 `t_enter + 1`，只能比原节拍更晚。

第一个 packet 在 `t = 0` 申请 Credit，配置有效时立即发送。每个成功入队且还有后续 packet 的条目后面都跟着到下一 cycle 的等待，所以即使发送后余额仍足够支付下一包，下一包也最早只能在成功入队后的下一 cycle 提交；最后一个 packet 入队后直接结束，不需要再等。每个 cycle 至多产生一条 `PacketSendRecord`。`sender_middle_fifo` 的已接受条目数始终不超过正整数 `Cin`；输入容量满时多出的那一个包仍只是 Sender 挂起的 `put` 请求，尚未进入 Store。这个 `timeout(1)` 只占据入队后的下一个发送名额，不等待输出完成。

Credit 不足时，发送进程在已经轮到下一次发送机会后挂起于 `acquire`，MiddleLayer 和 OutputLayer 继续推进。在某个 Data 完成的 cycle，`release(1)` 触发对应的 `ContainerGet`，发送进程就在该 cycle 恢复并发送队头 packet，不需要额外的 `timeout(0)` 或延后一拍。这是“Credit 同一 cycle 返还、同一 cycle 可用”的情形。若发送端在该 cycle 已经发送过 1 个 packet，则它正等待到下一 cycle 的节拍超时，即使随后还有 Credit 入账，也不能在同一 cycle 发送第二个。

发送端不计算中间层延迟，也不释放 Credit；它只向 `sender_middle_fifo` 写入，不读取两个 FIFO，也不查看中间层或输出层的处理状态。有限 `Cin` 满造成的等待由 Store 的 `put` 事件直接表达，不读取 `Store.items`、不轮询容量。发送进程在最后一个条目成功入队后自然结束，随后是否到达和输出由 MiddleLayer、OutputLayer 决定。

### 7.1 Credit 不足与同一 cycle 唤醒

下图对应 Sender 已经获得发送资格并调用 `acquire(n)`、但余额暂时不足的情形。它说明一个 Data 完成如何在同一 cycle 释放等待中的 Sender。若 Sender 此时仍处于上一包入队后的 `timeout(1)`，则它还没有调用 `acquire`，本次返还的 Credit 只能等它下一次申请时使用，不能提前结束这段节拍等待。

```mermaid
sequenceDiagram
    participant S as Sender
    participant C as CreditPool
    participant R as SimulationRecorder
    participant Q1 as sender_middle_fifo
    participant O as OutputLayer

    Note over S: 已轮到下一次发送机会，队头 packet 需要 n 个 Credit
    S->>C: get(n)
    C-->>S: 余额不足，事件等待；Sender 挂起，尚未扣减 Credit
    Note over O: 某个 Data 的 timeout(S) 到期，cycle t = end_cycle
    O->>R: record_data_output(...)
    O->>C: put(1) 返还 1 个 Credit
    Note over C: 余额增加；达到 n 时触发等待中的 get(n)
    C-->>S: 同一 cycle t 唤醒并原子扣减 n
    Note over S: t_send = t
    S->>R: record_send(packet_id, t)
    S->>Q1: put(TimedPacket(packet, t))
    Note over S: 有空位则同一 cycle 入队；若有后续包，再 timeout(1) 到 t+1
```

`CreditPool.get/put` 是 SimPy 的原子事件：输出层 `put(1)` 增加余额并可能唤醒等待中的 `get(n)`，Sender 在同一个 `env.now = t` 恢复，随后才记录发送并尝试写入第一个 FIFO。它能否此时成功写入取决于是否有容量槽位（见下一节）；即使在同一 cycle 输出层还要开始当前 packet 的下一个 Data，两个进程也共享同一个模拟时刻，互不推迟。

### 7.2 输入 FIFO 满时的背压时序

下图展示第 12 节“输入 FIFO 容量 1 反压”场景的关键 cycle：`C0 = 4`、`D = 5`、`S = 1`、`Cin = 1`、`Cout = -1`，四个 packet 各含一个 Data。为突出 Sender 与第一个 FIFO 的交互，图中用注释概括 MiddleLayer 的输出与记录动作。

```mermaid
sequenceDiagram
    participant S as Sender
    participant C as CreditPool
    participant R as SimulationRecorder
    participant Q1 as sender_middle_fifo 容量 1
    participant M as MiddleLayer

    Note over S,M: C0 = 4，D = 5，S = 1，Cin = 1，Cout = -1；每包数据量 1
    Note over S,M: cycle 0
    S->>C: get(1)，成功并扣减
    S->>R: record_send(P0, 0)
    S->>Q1: put(TimedPacket(P0, 0))，成功
    Q1-->>M: get() 取走 P0，槽位释放；M 等待 D = 5
    Note over S,M: cycle 1
    S->>C: get(1)，成功并扣减
    S->>R: record_send(P1, 1)
    S->>Q1: put(TimedPacket(P1, 1))，成功
    Note over Q1: P1 驻留，容量 1 已满
    Note over S,M: cycle 2
    S->>C: get(1)，成功并扣减（余额 1）
    S->>R: record_send(P2, 2)
    S->>Q1: put(TimedPacket(P2, 2))
    Q1-->>S: 队列满，put 挂起；Credit 不退回，时间戳仍为 2
    Note over M: cycle 5：P0 到期并成功写入输出 FIFO，记录到达 P0@5
    Q1-->>M: M 取走 P1，立即释放槽位
    Q1-->>S: 接受等待中的 P2，仍带 send_cycle = 2
    Note over S: put 恢复后执行 timeout(1)，最早到 cycle 6 才申请下一包
    Note over S,M: cycle 6：Sender 记录 P3@6，并最终在同一 cycle 成功入队；M 取走 P2 后继续转发
```

关键区别是 `P2` 的发送记录与 Credit 扣减在 cycle 2 已经发生，而它的 `put` 到 cycle 5 才成功。`MiddleLayer.get()` 取走 `P1` 释放槽位后，等待中的 `P2` 才真正进入 FIFO；Sender 从 `put` 恢复后仍要执行 `timeout(1)`，所以 `P3` 最早在 cycle 6 发送，而不是在 cycle 5 补发。这给出第 12 节表中的发送 cycle `0、1、2、6`。

## 8. MiddleLayer 实现

MiddleLayer 只有一个长期运行的转发进程：它依次从 `sender_middle_fifo` 取出 `TimedPacket`，以条目内的发送时间戳计算最早到期时刻，同时维护自身每 cycle 至多发送 1 个 Packet 的节拍。到计划 cycle 后，它尝试把原始 `Packet` 写入 `middle_output_fifo`；只有 `put` 实际成功才记录到达。有限 `Cout` 已满时，进程挂起在这个 `put` 上，不能继续取下一个条目。它不使用 v0.1 的 `submit`，也不为每个 packet 创建转发进程。

| 接口 | 签名 | 职责 | 结果 |
|---|---|---|---|
| 构造 | `__init__(self, env: simpy.Environment, delay_cycles: int, sender_middle_fifo: simpy.Store, middle_output_fifo: simpy.Store, recorder: SimulationRecorder) -> None` | 保存环境、固定延迟、两级 FIFO 和记录器 | 无返回值；不在构造时创建进程 |
| 启动 | `start(self) -> simpy.Process` | 调用 `env.process(self._forward)` 并返回进程句柄 | 启动唯一转发进程；组装入口在 `t = 0`、OutputLayer 之后、Sender 之前启动它 |
| 转发循环 | `_forward(self) -> Generator[simpy.Event, None, None]` | 持续从输入 FIFO 取条目，按发送时间戳和自身节拍得到 `eligible_cycle`，到计划时刻尝试把至多 1 个 Packet 写入输出 FIFO；`put` 成功后才记录实际到达 | 正常运行期间不退出；输入 FIFO 为空、尚未到计划时刻或输出 FIFO 满时挂起；仿真在事件队列为空时结束 |

`_forward` 在进程内维护局部整数 `next_middle_send_cycle`，初值为 0，表示中间层下一次允许向输出 FIFO 发送的最早 cycle。对它取到的每个条目执行以下步骤：

1. **从第一个 FIFO 取条目。** `timed_packet = yield sender_middle_fifo.get()`。FIFO 为空时进程挂起，直到 Sender 写入一个 `TimedPacket`；非空时立即取出队头条目，不推进时间。
2. **按发送时间戳和自身节拍计算计划时刻。** 取出 `packet = timed_packet.packet`、`send_cycle = timed_packet.send_cycle`，计算 `earliest_cycle = send_cycle + delay_cycles`，再计算 `eligible_cycle = max(earliest_cycle, next_middle_send_cycle)`。这里既使用条目内的发送时间戳，也使用中间层上一次实际成功写入留下的节拍限制；不从当前时间重新起算一个完整延迟。
3. **等待到计划时刻。** 计算 `wait_cycles = eligible_cycle - int(env.now)`。若 `wait_cycles > 0`，执行 `yield env.timeout(wait_cycles)`，进程在 `eligible_cycle` 恢复；若 `wait_cycles <= 0`，不创建超时，在当前 cycle 尝试写入。有限 `Cin` 造成的入队延迟可能让当前时间已晚于 `eligible_cycle`，此时不补等也不重算发送时间戳。
4. **尝试写入第二个 FIFO，满时等待。** 执行 `yield middle_output_fifo.put(packet)`，把从 `TimedPacket` 解包出的原始 `Packet` 提交给 OutputLayer。`Cout = -1` 或 FIFO 尚有空位时，put 立即成功。有限 `Cout` 已满时，put 事件保持等待：该包尚未进入输出 FIFO，没有到达记录，MiddleLayer 也不会取输入 FIFO 的下一条目。OutputLayer 的 `get()` 取走队头条目并释放槽位后，Store 接受这个等待中的 `put`。
5. **记录实际到达，并占用节拍。** `yield put` 成功后读取 `t_out = int(env.now)`，调用 `recorder.record_arrival(packet.packet_id, t_out)` 追加 `PacketArrivalRecord`，再令 `next_middle_send_cycle = t_out + 1`。因此到达记录写的是实际成功写入的 cycle，可能是计划时刻，也可能是输出 FIFO 腾出槽位的更晚 cycle；随后再回到第 1 步取下一个条目。

单个顺序转发进程即可同时满足延迟和节拍，原因如下：

- **Sender 节拍使计划时刻两两错开。** Sender 的 `send_cycle` 严格递增，至少相差 1；第一个 FIFO 中各条目按发送顺序被接受。`D` 固定且非负，因此 `earliest_cycle = send_cycle + D` 也严格递增，至少相差 1。若上一包在 `p` 成功写入输出 FIFO，则 `next_middle_send_cycle = p + 1`，下一包的 `earliest_cycle` 至少为上一包 `earliest_cycle + 1`。在输入不同时拖晚、输出 FIFO 不堵的计划时刻，下一包在 `max(earliest, p + 1) = earliest` 成功写入，自身节拍检查不会额外顺延。若上一包因容量或人工注入被拖到 `p > send_cycle_prev + D`，则下一包的 `eligible_cycle` 还可能由 `p + 1` 决定；每 cycle 仍至多成功写入 1 个 Packet。
- **FIFO 中的后续包仍按原始发送时间戳计时。** 当前条目等待或阻塞期间，后面的 `TimedPacket` 留在第一个 FIFO，并未丢失。当前条目成功写入后，循环以零时间 `get` 取下一个条目，用其原始 `send_cycle` 重新算 `earliest_cycle`，再只等待 `max(0, eligible_cycle - int(env.now))`，而不是从出队时刻再等一个完整 `D`。若有限 `Cin` 使条目入队时已经超过原计划时刻，则等待 0 cycle 并立即尝试写入。
- **自身节拍限制是独立检查。** `max(earliest_cycle, next_middle_send_cycle)` 不只依赖上游已经限速。若绕过 Sender，直接向输入 FIFO 放入多条同一 cycle 已到期或更早到期的条目，第一条成功写入后 `next_middle_send_cycle` 立即设为实际成功 cycle + 1，后续条目至少被顺延到下一 cycle，每 cycle 仍然至多成功写入 1 个 Packet。若输出 FIFO 满，第二条还可能在 `put` 上进一步等待；那种等待属于容量背压，不改变其实际到达记录必须与成功写入同一 cycle 的规则。
- **容量背压按层传播。** `sender_middle_fifo` 满时，Sender 挂起在 `put`，已经扣减的 Credit 和已经记录的时间戳不回滚；MiddleLayer 的 `get()` 释放槽位后 `put` 当拍可被接受，Sender 下一 cycle 才再提交。`middle_output_fifo` 满时，MiddleLayer 持有已从输入 FIFO 取走的当前条目并挂起在 `put`，不再取输入 FIFO；OutputLayer 完成当前 packet 后执行 `get()`，取其队头并释放槽位，等待中的 Middle `put` 可在同一个 cycle 被接受。OutputLayer 不等待任何上游分析，仍按通道节奏继续运行。典型 `Cin = -1` 使 Sender 不受输入容量阻塞；典型 `Cout = 2` 只允许两个已到达 packet 在输出 FIFO 中等待取走，当前正在输出的 packet 已被取走，不计入槽位。
- **`D = 0` 可同 cycle 到达，但每 cycle 至多一次。** Sender 在 `t` 发送并提交条目后，下一个 packet 最早下一 cycle。MiddleLayer 在 `t` 被非空输入 FIFO 唤醒，取到首条目后 `earliest_cycle = t`，若 `next_middle_send_cycle <= t` 则 `eligible_cycle = t`、`wait_cycles <= 0`。若此时输出 FIFO 有空位，`put` 在 `env.now = t` 立即成功，随后才记到达 `t` 并令下一允许 cycle 为 `t + 1`。若 OutputLayer 正在等待且 FIFO 为空，它可在同一 `env.now = t` 被唤醒并开始 Data；若 FIFO 已满，MiddleLayer 挂起，直到 OutputLayer 的 `get()` 释放槽位，实际到达可能是更晚 cycle，下一允许 cycle 也随之推迟。同拍不会产生第二条到达记录。
- **顺序严格保持。** MiddleLayer 只有一个顺序循环，总是先完整处理队头条目再取下一个，不会让短包或更早到期的后续条目插队；满输出 FIFO 时也不会越过当前条目去写后面的包。第二个 FIFO 保持成功写入顺序，唯一的输出消费进程按该顺序取包。容量正整数时 Store 内部已驻留条目数不超过容量，`-1` 时无限制。仿真不依赖 wall clock，也不使用随机数。

中间层不修改 `Packet.packet_id` 或 `data_count`，不拆包，也不按 Data 创建事件；它只把第一个 FIFO 的带时间戳条目转换为第二个 FIFO 的原始 Packet，并在 `put` 实际成功的 cycle 记录到达。因此 `arrival_cycle` 始终不小于 `send_cycle + D`；只有输出 FIFO 在计划 cycle 有空位且输入未拖晚时才取等号。

### 8.1 按原始发送时间戳计算剩余等待

下图对应无界 FIFO、`D = 2`、三个单 Data 的 packet 在 cycle 0、1、2 发送的情形。它重点展示 MiddleLayer 对已经在输入 FIFO 中排队的条目只等待剩余时间，而不是每次从 `get()` 返回时重新等待完整 `D`；为聚焦第二个 FIFO 的写入和到达记录，图中省略 OutputLayer 的输出过程。

```mermaid
sequenceDiagram
    participant S as Sender
    participant Q1 as sender_middle_fifo
    participant M as MiddleLayer
    participant R as SimulationRecorder
    participant Q2 as middle_output_fifo

    Note over S,Q2: Cin、Cout 均为 -1，D = 2；P0、P1、P2 的发送时间戳依次为 0、1、2
    S->>Q1: cycle 0：put(TimedPacket(P0, 0))
    Q1-->>M: get() 取到 P0，立即腾出槽位
    Note over M: earliest = 0 + 2 = 2，next = 0<br/>eligible = max(2, 0) = 2；timeout(2) 等到 cycle 2
    S->>Q1: cycle 1：put(TimedPacket(P1, 1))
    S->>Q1: cycle 2：put(TimedPacket(P2, 2))
    Note over Q1: P1、P2 留在输入 FIFO；M 正在等待 P0 到期
    M->>Q2: cycle 2 被唤醒：put(P0) 成功
    M->>R: record_arrival(P0, 2)
    M->>M: next = 2 + 1 = 3
    M->>Q1: 同 cycle 立即 get() 取到 P1
    Note over M: earliest = 1 + 2 = 3，eligible = max(3, 3) = 3<br/>当前 now = 2，只再等 1 个 cycle
    M->>Q2: cycle 3：put(P1) 成功
    M->>R: record_arrival(P1, 3)
    M->>M: next = 3 + 1 = 4
    M->>Q1: 同 cycle 立即 get() 取到 P2
    Note over M: earliest = 2 + 2 = 4，eligible = max(4, 4) = 4<br/>当前 now = 3，只再等 1 个 cycle
    M->>Q2: cycle 4：put(P2) 成功
    M->>R: record_arrival(P2, 4)
```

在 cycle 2，MiddleLayer 成功写出 `P0` 后立即以零时长 `get()` 取到 `P1`；此时模拟时钟仍为 2。`P1` 的时间戳为 1，所以最早到达是 3，只差 1 个 cycle；若错误地从出队时刻重新加完整 `D`，就会得到到达 cycle 4，与图中的 `record_arrival(P1, 3)` 和第 12 节验收结果不符。`P2` 在 cycle 3 被取出时同理只等 1 个 cycle，最终到达 cycle 为 2、3、4。

### 8.2 输出 FIFO 满时的背压时序

下图展示第 12 节“输出 FIFO 容量 2 绑定”场景的关键 cycle：`C0 = 4`、`D = 0`、`S = 5`、`Cin = -1`、`Cout = 2`，四个 packet 各含一个 Data。Sender 写入第一个 FIFO 的过程用注释概括，图聚焦 MiddleLayer 在第二个 FIFO 上的等待、到达记录的时机以及 OutputLayer 的槽位释放。

```mermaid
sequenceDiagram
    participant S as Sender
    participant Q1 as sender_middle_fifo
    participant M as MiddleLayer
    participant Q2 as middle_output_fifo 容量 2
    participant R as SimulationRecorder
    participant O as OutputLayer

    Note over S,O: C0 = 4，D = 0，S = 5，Cin = -1，Cout = 2；四包各含 1 个 Data
    Note over S,Q1: cycle 0、1、2、3：Sender 依次写入 P0、P1、P2、P3，均成功
    Q1-->>M: cycle 0：get() 取到 P0
    M->>Q2: put(P0) 成功，驻留 [P0]
    M->>R: record_arrival(P0, 0)
    M->>M: next = 1
    Q2-->>O: get() 取走 P0，驻留 []；开始 Data [0, 5)
    Q1-->>M: 同 cycle 立即取到 P1，等到 cycle 1
    Note over M,Q2: cycle 1：put(P1) 成功，驻留 [P1]，记录到达 1；同 cycle 取 P2 等到 2
    Note over M,Q2: cycle 2：put(P2) 成功，驻留 [P1, P2]，记录到达 2；容量满；同 cycle 取 P3 等到 3
    M->>Q2: cycle 3：put(P3)
    Q2-->>M: 队列已满，put 挂起；P3 尚未入队，不记录到达
    Note over O: cycle 5：P0 的 Data 完成；O 记录输出并 release(1)
    O->>Q2: get() 取走队头 P1，释放一个槽位
    Q2-->>M: 接受等待中的 put(P3)，驻留变为 [P2, P3]
    M->>R: record_arrival(P3, 5)
    M->>M: next = 6
    Note over O: 同一个 cycle 5 立即开始 P1 的 Data [5, 10)
```

`P0` 在 cycle 0 已被 OutputLayer 取走，正在输出且不占容量；到 cycle 2，FIFO 中驻留的 `P1`、`P2` 已填满两个槽位。`P3` 的 `put` 从计划 cycle 3 一直等到 cycle 5：直到 `P0` 最后一个 Data 完成，OutputLayer 才回到 `get()` 取走 `P1` 并释放槽位，等待中的 `put(P3)` 才被接受，因此到达记录是 `P3@5`，不是计划时刻 3。此时 `P2`、`P3` 已按序留在 FIFO，OutputLayer 可连续输出，所以 `P3` 的到达推迟没有改变输出区间和 `makespan = 20`；MiddleLayer 下一次允许写入也要到 cycle 6。

## 9. OutputLayer 实现

| 接口 | 签名 | 职责 | 结果 |
|---|---|---|---|
| 构造 | `__init__(self, env: simpy.Environment, middle_output_fifo: simpy.Store, service_cycles: int, credits: CreditPool, recorder: SimulationRecorder) -> None` | 保存来自 MiddleLayer 的 FIFO、固定输出时长和两个协作者 | 无返回值；不在构造时创建进程 |
| 启动 | `start(self) -> simpy.Process` | 调用 `env.process(self._consume)` 并返回进程句柄 | 启动唯一消费进程；组装入口保证它先于 MiddleLayer 和发送进程启动 |
| 消费循环 | `_consume(self) -> Generator[simpy.Event, None, None]` | 串行消费全部 packet 和 Data，并在每个 Data 完成时返还 Credit | 正常运行期间不退出；仿真在事件队列为空时结束 |

`_consume` 的外层循环执行 `packet = yield middle_output_fifo.get()`。取到的是 MiddleLayer 已解包的原始 `Packet`。若 FIFO 为空，消费进程挂起；一旦 MiddleLayer 在某个允许发送且 FIFO 有空位的 cycle 成功执行 `middle_output_fifo.put(packet)`，`Store` 唤醒它并在该到达 cycle 返回 packet。若调用 `get()` 时 FIFO 已有 packet，事件立即成功，不推进时间。`get()` 把队头条目从 Store 移除，因此立即释放一个 `Cout` 槽位；若 MiddleLayer 正在等待输出 FIFO 的槽位，这次移除可在同一个 cycle 接受其等待中的 `put`，MiddleLayer 随即记录实际到达。OutputLayer 只在准备开始一个 packet 时调用 `get()`：要么它空闲地等在这里，要么它刚完成上一个 packet；当前正在输出、已被取走的 packet 不再占用 Store 槽位。`simpy.Store` 按成功写入顺序出队且该进程是唯一消费者，所以到达顺序就是取包顺序。MiddleLayer 已保证每 cycle 至多成功写入 1 个 packet，OutputLayer 不再另设到达节流，只按单通道串行规则处理 FIFO 中已有的 Packet。

取到一个 packet 后，内层循环严格按 `data_index = 0, 1, ..., data_count - 1` 逐个处理 Data，全部处理完才回到外层的 `get()`。因此包内 Data 不交错，后到的 packet 即使更短也不能插队。每个 Data 的处理顺序是：

1. 以 `start_cycle = int(env.now)` 记下开始时刻，然后 `yield env.timeout(service_cycles)`。通道被占用整个 `S` 个 cycle，期间该进程不会回到 `get()`。
2. 在 `end_cycle = int(env.now) = start_cycle + S` 恢复，调用 `recorder.record_data_output(packet.packet_id, data_index, start_cycle, end_cycle)`。
3. `yield credits.release(1)`。该事件在同一个 `end_cycle` 立即成功，并触发正在等待的发送端 `acquire`（如果有）。
4. 继续内层循环。`release` 的 `put` 事件已经成功，不推进时间，所以下一个 Data 以同一个 `end_cycle` 作为 `start_cycle` 开始；若当前 packet 已全部完成，则回到 `get()`，队列中已有 packet 时同样在当前 cycle 立即取到并开始。

最后一个 Data 完成时，第 3 步先返还 Credit，然后进程回到空的 `middle_output_fifo.get()` 等待。此时没有其他进程或超时事件，`env.run()` 返回，`final_credits` 已经是 `C0`。输出层不自行判断“是否最后一个 Data”，也不维护 Credit 余额副本。

### 9.1 消费循环的状态迁移

下图把 OutputLayer 进程的重复行为概括为三个状态。状态表示进程当前挂在哪个事件上，不是新增对象或额外状态字段；“记录并返还”是同一个完成 cycle 内的两个零时长动作。

```mermaid
stateDiagram-v2
    state "等待 packet：挂起在 middle_output_fifo.get()" as WaitForPacket
    state "输出第 i 个 Data：timeout(S)" as ServingData
    state "记录并返还：record_data_output，然后 put(1)" as RecordRelease

    [*] --> WaitForPacket
    WaitForPacket --> ServingData: get() 成功，start_cycle = int(env.now)
    ServingData --> RecordRelease: timeout 到期，end_cycle = start_cycle + S
    RecordRelease --> ServingData: 包内还有后续 Data，同一 cycle 开始下一个
    RecordRelease --> WaitForPacket: 当前包完成，同一 cycle 回到 get()

    note right of WaitForPacket
        外层 get() 取走队头 packet 时立即释放一个 Cout 槽位。
        若 MiddleLayer 正等待 put，它可在同一 cycle 被唤醒。
        回到这里时若 FIFO 非空，get() 立即成功，不推进时间。
    end note
    note left of RecordRelease
        先追加 DataOutputRecord，再向 CreditPool put(1)。
        两步都不推进模拟时间。
    end note
```

状态图没有正常终止状态：完成最后一个 Data 后，OutputLayer 仍回到“等待 packet”。此时它停在空 `get()`，发送与中间进程也都在空等，事件队列为空，因此 `env.run()` 返回；仿真并不需要 OutputLayer 主动结束。

## 10. SimulationRecorder 与 CreditSimulation

`SimulationRecorder` 是 `simulation.py` 中的内部协作者，只保存三个按追加顺序排列的列表。

| 接口 | 签名 | 行为 |
|---|---|---|
| 记录发送 | `record_send(self, packet_id: int, cycle: int) -> None` | 追加 `PacketSendRecord(packet_id, cycle)`，其中 `cycle` 作为 `send_cycle` |
| 记录到达 | `record_arrival(self, packet_id: int, cycle: int) -> None` | 追加 `PacketArrivalRecord(packet_id, cycle)`，其中 `cycle` 作为 `arrival_cycle`；MiddleLayer 只在 `middle_output_fifo.put` 成功后用该 `env.now` 调用它 |
| 记录输出 | `record_data_output(self, packet_id: int, data_index: int, start_cycle: int, end_cycle: int) -> None` | 追加 `DataOutputRecord` |
| 生成结果 | `build_result(self, initial_credits: int, final_credits: int, makespan: int) -> SimulationResult` | 将三个列表转为 tuple，与余额和 makespan 一起封装为不可变结果；可在仿真结束后调用多次 |

`CreditSimulation` 只负责组装和收尾：

| 接口 | 签名 | 行为 |
|---|---|---|
| 构造 | `__init__(self, config: SimulationConfig) -> None` | 只保存配置，不创建 SimPy 对象 |
| 运行 | `run(self) -> SimulationResult` | 按第 2.3 节步骤创建并运行一套新对象；结束后用 `credits.available` 和 `int(env.now)` 调 `build_result` 返回结果 |

`run()` 的设计不包含断言、日志打印或循环后修正。所有结果都能从已记录的发送、到达和输出事件以及两个余额字段直接核对。

## 11. 同一 cycle 语义如何得到保证

实现不编写显式的“阶段 1/2/3/4”调度器，而是让发送端等待 Credit、发送资格和输入 FIFO 槽位，中间层等待 FIFO 条目、计划时刻和输出 FIFO 槽位，输出层等待 FIFO 包和服务时间。满队列由 `put` 事件挂起，并由消费者的 `get` 同步唤醒；同一 cycle 内可见结果与规格阶段语义一致，关键边界如下：

- **Credit 在完成 cycle 立即见证。** 输出进程由 `timeout(S)` 在 `t` 唤醒后，记录该 Data 完成并执行 `yield credits.release(1)`。若发送进程已通过发送间隔限制并挂起在 `ContainerGet`，`ContainerPut` 在同一次事件处理中提高余额并唤醒它，发送进程在同一个 `env.now = t` 恢复，记录 `send_cycle = t`，并向输入 FIFO 提交 `TimedPacket`。若输入 FIFO 有空位，put 当拍成功；若满，put 等待，但已记录的发送时间仍是 `t`。若等待发送的进程在 completion 前余额就已足够，它也可能先成功申请；无论同 cycle 立即事件谁先被调度，可见结果都满足：发送时余额足够、完成当拍返还 1、该 cycle 至多一次发送提交、结束后余额与先返还后发送相同。
- **同 cycle 立即复用，但遵守发送名额。** 只要发送端已经轮到下一次发送机会并因余额不足挂起，在某个 Data 完成的 cycle，`release(1)` 就让它在同一 cycle 重新尝试；够则立即提交发送。因此规格示例中 `t = 10` 的余额可以在同一个 cycle 完成 `0 -> 1 -> 0` 的发送，不会滑到 `t = 11`。若它在该 cycle 已经提交过 1 个 packet，则正处于等待入队或入队后的 `timeout(1)` 中，即使后续余额充足也不能在同一 cycle 提交第二个包。
- **完成同 cycle 开始下一个 Data，并可能唤醒等待中的到达。** `release(1)` 的事件在 `t` 已经成功，输出进程恢复后 `env.now` 不变，于是下个 Data 的 `start_cycle` 仍是 `t`；若当前包已完成，则回到 `get()`。第二个 FIFO 已有 packet 时立即取队头并释放一个槽位；若 MiddleLayer 正因 FIFO 满挂在 `put` 上，这次槽位释放可在同一个 `t` 接受该条目，MiddleLayer 随后写到达记录 `t` 并设置下一允许 cycle `t + 1`。若没有待输出 Data 且没有可写入的条目，进程停在 `middle_output_fifo.get()`，由 MiddleLayer 的下一次成功 `put` 唤醒。
- **按原始发送时间戳计算剩余等待，而非从出队时刻加 `D`。** Sender 在 `t` 扣 Credit 的条目带有 `send_cycle = t`；即使有限 `Cin` 使它更晚才实际入队，时间戳仍不变。若它在第一个 FIFO 中排在当前条目后面，MiddleLayer 取出它后仍以 `earliest_cycle = t + D` 和 `next_middle_send_cycle` 计算 `eligible_cycle`，只等待剩余时间。例如无容量阻塞的 `((1, 1, 1), 3, 2, 1)` 中三包分别在 0、1、2 发送；MiddleLayer 在 2 成功写入首包后立即取到第二包，第二包最早到达为 3，因此只等 1 cycle，而不是从 2 再等完整 `D = 2`。三包分别在 2、3、4 成功写入，严格一包一拍。若取出时已经晚于 `eligible_cycle`，不再补等也不再从当前时刻重加 `D`。
- **`D = 0` 可同 cycle 到达，但只有一包。** Sender 在 `t` 提交 `TimedPacket(packet, t)` 后，须先让该条目成功入队，再经过 `timeout(1)`，最早下一 cycle 才申请下一包。MiddleLayer 在 `t` 取到首条目后算出 `earliest_cycle = t`，且首包时 `next_middle_send_cycle <= t`，所以 `eligible_cycle = t`、`wait_cycles <= 0`，不创建超时，随即 `yield middle_output_fifo.put(packet)`。若此时有空位，put 在 `env.now = t` 立即成功，随后才记录到达 `t` 并设置 `next_middle_send_cycle = t + 1`；若输出 FIFO 已满，put 保持等待，直到 OutputLayer 的 `get()` 释放槽位，实际到达 cycle 与下一允许 cycle 都以这次成功时刻为准。成功写入后若输出层此刻空闲且 FIFO 中只有这一待取条目，`put` 唤醒等待中的 `get()`，Data 就在同一 cycle 开始；若输出层正忙，包按序留在 FIFO。同拍不会成功写入第二次。
- **Store 满队列在同 cycle 被 `get()` 唤醒。** `sender_middle_fifo` 满时，Sender 的 `put` 保持等待；MiddleLayer 从输入 FIFO `get()` 当前条目的同一次腾槽动作会接受该等待中的条目。Sender 随后才创建到下一 cycle 的 `timeout(1)`，所以不会因为槽位刚释放就在同一 cycle 多提交一包。`middle_output_fifo` 满时同理，OutputLayer 的 `get()` 释放槽位可让 MiddleLayer 的等待 `put` 在同一 cycle 完成，记录实际到达；下一次 Middle 成功写入仍须到至少下一 cycle。两者都不需要 `timeout(0)`，也没有轮询循环。
- **同一时刻的事件不越过每层节拍。** 一个 cycle 内可以同时发生一个 Data 完成、Sender 提交一个 Packet、MiddleLayer 成功写入一个 Packet（包括 `D = 0` 刚提交的同一条目）以及 OutputLayer 开始一个 Data，但每层最多一次发送提交或成功写入。MiddleLayer 按输入顺序单循环处理，第二个 FIFO 保持其成功写入顺序，唯一的 OutputLayer 消费进程按到达顺序取包。模型不依赖 wall clock，也不使用随机数，因此相同配置的每次运行产生相同的顺序和时刻。

上述规则与规格第 4 节的阶段结果一致；不需要额外的 `timeout(0)` 来“让出”发送、槽位释放或完成事件，也不对最后一包创建多余超时。

## 12. 验证方案

实现完成后以公共 API `CreditSimulation(config).run()` 运行以下场景。表内区间均为 `[start, end)`，Credit 为最终余额，`P0@0` 表示 P0 在 cycle 0 发送或到达。前五组使用 `(Cin, Cout) = (-1, -1)` 作为前版无界回归基线；末两组分别采用典型输出容量和有限输入容量，验证 `-1` 映射与背压。

| 场景 | 输入 `(packet_sizes, C0, D, S)` | `(Cin, Cout)` | 预期要点 |
|---|---|---|---|
| 单包直通 | `((2,), 2, 3, 2)` | `(-1, -1)` | 发送 `P0@0`；到达 `P0@3`；输出区间 `[3, 5)`、`[5, 7)`；`makespan = 7`；Credit 2 |
| 发送端每 cycle 至多 1 个 packet | `((1, 2, 1), 4, 1, 1)` | `(-1, -1)` | 发送 `P0@0`、`P1@1`、`P2@2`；到达 `P0@1`、`P1@2`、`P2@3`；Data 输出区间 `[1,2)`、`[2,3)`、`[3,4)`、`[4,5)`，输出完成 cycle 依次为 2、3、4、5；`makespan = 5`；Credit 4 |
| 规格计算示例 | `((2, 3, 1), 3, 2, 2)` | `(-1, 2)` | 采用典型配置；输出 FIFO 容量未绑定。发送 cycle 为 0、6、10；到达 cycle 为 2、8、12；Data 输出区间依次为 `[2,4)`、`[4,6)`、`[8,10)`、`[10,12)`、`[12,14)`、`[14,16)`；`makespan = 16`；Credit 3 |
| 排队条目按原始发送时间戳剩余等待 | `((1, 1, 1), 3, 2, 1)` | `(-1, -1)` | 发送 `P0@0`、`P1@1`、`P2@2`；到达 `P0@2`、`P1@3`、`P2@4`；输出区间 `[2,3)`、`[3,4)`、`[4,5)`；`makespan = 5`；Credit 3。`D = 2` 大于连续发送间隔 1，若从出队时重等完整 `D`，到达会变成 4、5、6，因此本场景可区分该错误 |
| 零延迟到达与发送节拍 | `((1, 1), 2, 0, 2)` | `(-1, -1)` | 发送 `P0@0`、`P1@1`；到达 `P0@0`、`P1@1`；输出区间 `[0, 2)`、`[2, 4)`；`makespan = 4`；Credit 2 |
| 输出 FIFO 容量 2 绑定 | `((1, 1, 1, 1), 4, 0, 5)` | `(-1, 2)` | 发送 `P0@0`、`P1@1`、`P2@2`、`P3@3`；到达 `P0@0`、`P1@1`、`P2@2`、`P3@5`；输出区间 `[0,5)`、`[5,10)`、`[10,15)`、`[15,20)`；`makespan = 20`；Credit 4。P1、P2 两个槽位已满，P3 的 put 等到 P0 完成、OutputLayer 在 cycle 5 取走 P1 时成功。改为 `Cout = -1` 时仅 P3 的到达提前为 3，输出与 makespan 不变 |
| 输入 FIFO 容量 1 反压 | `((1, 1, 1, 1), 4, 5, 1)` | `(1, -1)` | 发送 `P0@0`、`P1@1`、`P2@2`、`P3@6`；到达 `P0@5`、`P1@6`、`P2@7`、`P3@11`；输出区间 `[5,6)`、`[6,7)`、`[7,8)`、`[11,12)`；`makespan = 12`；Credit 4。P2 在 cycle 2 提交时 FIFO 已满，put 等到 cycle 5 才被接受，Sender 到 cycle 6 才提交 P3。改为 `Cin = -1` 时发送变为 0、1、2、3，到达变为 5、6、7、8，`makespan = 9` |

表内前五组用于回归无界基线：Sender 节拍、Credit 同一 cycle 复用、示例顺序、MiddleLayer 对已排队条目按原始发送时间戳计算剩余等待，以及 `D = 0` 时每 cycle 至多一次到达。第六组验证典型 `Cout = 2` 只允许两个成功到达的 packet 留在输出 FIFO，被输出层取走正在处理的 P0 不计入槽位，且同一容量配置可改变到达记录而不一定改变 makespan。第七组验证有限 `Cin = 1` 时 Sender 在 `put` 上背压、原 `send_cycle` 不被重写、下一包要等实际入队后的下一 cycle。

另设一个组件级 MiddleLayer 节拍测试：绕过 Sender，直接向 `sender_middle_fifo` 连续放入两条 `TimedPacket`，令它们具有相同 `send_cycle = 0` 且 `delay_cycles = 0`，输入容量至少为 2，输出 FIFO 保持 `Cout = -1`；MiddleLayer 必须在 cycle 0 只成功写入第一条、cycle 1 才成功写入第二条。该注入故意违反 Sender 每 cycle 至多 1 包的前提，只用于验证 MiddleLayer 自身的 `next_middle_send_cycle` 限制确实独立生效；正常公共 API 场景不产生这种输入。

除精确时刻外，测试从结果重建每个 cycle 的 Credit 变化并检查规格第 5.2 节的不变量：

1. **记录完整且有序。** 每个 packet 恰有一条发送和到达记录，两者的 packet 顺序都与输入一致；同一组的 `send_cycle` 严格递增，`arrival_cycle` 也严格递增，即每 cycle 至多一次发送提交和一次成功到达；`data_outputs` 的 `(packet_id, data_index)` 序列等于输入展开后的顺序，没有遗漏或重复。
2. **时间关系与容量背压。** 正常公共 API 路径始终有 `arrival_cycle >= send_cycle + D`；只有输入未拖晚且输出 FIFO 在计划 cycle 有空位时取等号。无界基线与未填满容量的场景都必须取等号；有限容量导致背压的预期值见第六、七组。每个 `arrival_cycle` 必须是输出 FIFO `put` 实际成功的 cycle，每个 Data 的 `end_cycle == start_cycle + S` 且 `start_cycle >= arrival_cycle`，相邻 Data 不重叠。组件级人工注入只检查 MiddleLayer 每 cycle 至多一次成功写入；该注入下若无容量背压仍按自身节拍顺延。
3. **Credit 余额。** 在同一 cycle 中先计入结束于该 cycle 的输出返还，再按发送记录扣减包大小；从初值 `C0` 按事件演化得到的发送前余额必须足够，每个 cycle 结束后的余额都在 `[0, C0]`，最终等于 `initial_credits`。输入 FIFO 满时已经扣减的 Credit 不因 `put` 等待而退回或重复扣减。
4. **结束条件。** `makespan` 等于最大的 `end_cycle`；所有 Data 完成时 `final_credits == initial_credits`。有限正整数容量下模型仍应完成，不能因满队列死锁。

测试重点放在确会触发边界语义的组合：余额刚好等于队头包大小、Credit 返还同一 cycle 唤醒等待发送、发送后余额仍充足也须等下一 cycle 再发第二包、多个包在第一个 FIFO 排队后按原始发送时间戳只等剩余时间、`D = 0` 同 cycle 到达但不连发、输出排空后等待下一包、单独验证 MiddleLayer 的同拍到期间隔限制，以及两段 FIFO 的容量边界：`-1` 确为无界、正整数容量满时等待而非丢包或覆盖、消费者 `get()` 在同 cycle 释放槽位唤醒等待的 `put`、输入背压不影响已记录的发送时间、输出背压只在实际成功写入时记到达。对随机生成的小规模有效配置检查上述不变量和完成性。

设计阶段已用未落盘的临时 SimPy 原型验证（不是模型源码交付）。五组无界固定场景的发送、到达、输出区间、最终 Credit 和 makespan 均与原阶段参考结果一致；新增的典型 `Cout = 2` 场景得到发送 0、1、2、3，到达 0、1、2、5，输出区间 `[0,5)` 至 `[15,20)`，`makespan = 20`、Credit 4，且 `Cout = -1` 时仅 P3 到达提前为 3；`Cin = 1` 场景得到发送 0、1、2、6，到达 5、6、7、11，`makespan = 12`、Credit 4，而 `Cin = -1` 时发送 0、1、2、3、到达 5、6、7、8、`makespan = 9`。以 seed `20261219` 随机生成 1200 组有效配置（1–6 个 packet、每包 1–4 个 Data、`D` 为 0–3、`S` 为 1–3，`Cin`、`Cout` 各自取 `-1`、1、2、3），检查记录完整有序、到达不早于 `send_cycle + D`、输出区间与 Credit 守恒、完成性以及 Store 驻留条目数不超过正整数容量，全部通过；其中 309 组 `Cout = 2` 的输出区间与 makespan 和同配置 `Cout = -1` 完全一致。此前无界原型还以同 seed 对 2000 组随机配置对照过独立阶段参考模型，无不一致。

## 13. 范围外事项

不实现配置校验和异常分支；非法配置允许模型一直等待或出现未定义行为，不在本文规定错误结果。容量只接受 `-1` 或正整数；`-1` 在组装时映射为无限容量，不把负一直接传给 `simpy.Store`。不实现容量为 0 的会合语义、运行时动态改容量、满队列丢包或覆盖。也不实现丢包、超时、重传、乱序恢复、动态 Credit、多发送端、多输出通道、优先级、抢占、随机延迟或可变服务时长。不记录每个 cycle 的 Credit 余额快照；余额变化由发送和完成事件在测试中重建，避免为观测引入额外调度。不新增 Store 占用率的结果字段，容量行为通过到达、发送和输出记录及固定场景验证。
