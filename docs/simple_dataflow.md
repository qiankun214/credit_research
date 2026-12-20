# simple_dataflow：继承 Dataflow 的简单流控拓扑

`simple_dataflow` 是 [simple_dataflow.py](../scripts/simple_dataflow.py) 中的
`SimpleDataflow(Dataflow)` 示例，也是最完整的继承式用法：在 `__init__` 中
声明组件，在 `build()` 中连接组件并返回输入序列，然后调用继承的 `run()`。
绑定输入、启动、运行、状态查询及 VCD 导出都由 `Dataflow` 基类负责。

```text
             acquire(carried credits)              Packet
 CreditPool ───────────────────────▶ Sender ─────────────▶ Delayer
     ▲                                                        │
     │ release(Data.credits)                                  │ Packet
     │                                                        ▼
 CreditReturn ◀──────────────────── Data ─────────────── Expander
```

## 继承式拓扑定义

[scripts/simple_dataflow.py](../scripts/simple_dataflow.py) 的核心结构如下
（省略校验与命令行入口，完整实现以源码为准）：

```python
import simpy
from dataflow_sim import (
    CreditPool, CreditReturn, Data, Dataflow, Delayer, Expander, Packet, Sender,
)

DEFAULT_ITEMS = (
    Packet(1, (Data(11, cycles=1, credits=1), Data(12, cycles=2, credits=1)), cycles=1),
    Packet(2, (Data(21, cycles=1, credits=1),), cycles=1),
)

class SimpleDataflow(Dataflow):
    def __init__(
        self,
        *,
        env: simpy.Environment | None = None,
        initial_credits: int = 2,
        delay_cycles: int = 2,
        items=None,
        name: str | None = None,
    ) -> None:
        super().__init__(env=env, name=name)
        self.initial_credits = initial_credits
        self.delay_cycles = delay_cycles
        self._pending_items = DEFAULT_ITEMS if items is None else items

        # 只声明组件，按期望的 VCD scope 顺序挂为实例属性；此处不连接
        pool = CreditPool(self.env, initial_credits, name="credit_pool")
        self.sender = Sender(self.env, credits=pool, name="sender")
        self.delayer = Delayer(self.env, delay_cycles, name="delayer")
        self.expander = Expander(self.env, name="expander")
        self.returner = CreditReturn(self.env, pool, name="credit_return")
        self.pool = pool

    def build(self):
        # 在 build 中定义连接：三条中间链路的 Store 容量都是 1
        self.connect(self.sender, self.delayer, capacity=1)
        self.connect(self.delayer, self.expander, capacity=1)
        self.connect(self.expander, self.returner, capacity=1)
        # 在 build 中给出该拓扑的输入序列
        return self._pending_items
```

`Dataflow` 在首次 `start()`/`run()`/`to_vcd()`/`write_vcd()` 时才调用一次
`build()`；不会在 `__init__` 末尾自动调用。`build()` 返回的 `Packet`/`Data`
序列由基类快照为不可变 tuple，并交给唯一的 `Sender.set_items(...)`。
`SimpleDataflow(items=...)` 是可选注入入口：`build()` 返回的就是它；
不传时返回模块常量 `DEFAULT_ITEMS`。用户自己的拓扑也可以重写 `build()`，
直接返回字面构造的输入序列，完全不需要通过构造参数保存。

三个共享 Store 的容量统一为常量 `INTERMEDIATE_STORE_CAPACITY = 1`；同一链路
两端是同一个 `simpy.Store` 对象：

```text
sender.output_queue    is delayer.input_queue     capacity == 1
delayer.output_queue   is expander.input_queue    capacity == 1
expander.output_queue  is returner.input_queue    capacity == 1
```

`returner.output_queue` 是返还完成后的 Data 汇点，不属于中间链路，保持默认
无界；全部运行结束后其中依次是 `11`、`12`、`21`。CreditReturn 不增加延迟，
只在 Expander 输出 Data 时返还该 Data 的 `credits`；不会在 Delayer 输出处
提前返还，也不会重复返还。

`SimpleDataflow` 的属性（拓扑查询接口由 `Dataflow` 基类统一提供，子类不
另行定义专属别名）：

- `.name`：默认 `"simple_dataflow"`（类名 `SimpleDataflow` 的 snake_case）。
- `.env`、`.pool`、`.sender`、`.delayer`、`.expander`、`.returner`：
  基类创建或传入的环境、Credit 池以及按声明顺序收集的组件。
- `.components`：按 VCD scope 顺序返回
  `(sender, delayer, expander, returner, pool)`。
- `.data_components`：从 `.components` 中排除 CreditPool，按声明顺序返回
  `(sender, delayer, expander, returner)`；在任意拓扑下只表示可运行的数据
  组件，不承诺它们构成单一路径。
- `.intermediate_queues`：扫描当前同时被某个组件的 `output_queue` 与另一个
  组件的 `input_queue` 引用的共享 Store，按首次出现顺序去重返回。本示例
  在 `build()` 之前尚未连接，因此返回 `()`；`build()` 之后返回三个容量为 1
  的中间 Store，不包含 `returner.output_queue` 终端汇点。这里查询的是当前
  实际连接关系，手动提前调用 `connect()` 也会立即反映。
- `.items`、`.built`、`.started`、`.has_run`、`.default_output` 以及
  `run()`、`start()`、`to_vcd()`、`write_vcd()` 来自 `Dataflow` 基类。

`SimpleDataflow` 自己创建的组件使用固定名称：`sender`、`delayer`、
`expander`、`credit_return`、`credit_pool`。`CreditPool` 初始 Credit 来自
`initial_credits`，Delayer 的固定延迟来自 `delay_cycles`。

## 直接使用

继承类的典型用法只有：创建子类实例、调用 `run()`，需要时导出 VCD。

```python
from scripts.simple_dataflow import SimpleDataflow

flow = SimpleDataflow()                    # 声明拓扑，尚未 build/run
flow.run()                                 # 由基类 build、绑输入、启动并运行到结束
flow.write_vcd("out/simple_dataflow.vcd")  # 也可省略路径：默认 out/simple_dataflow.vcd
```

运行默认配置（`DEFAULT_ITEMS`、`initial_credits=2`、`delay_cycles=2`）后：

```python
flow.env.now == 6
flow.items == DEFAULT_ITEMS
flow.sender.recorder.input_cycles == (0, 1)
flow.sender.recorder.output_cycles == (0, 3)
flow.delayer.recorder.input_cycles == (0, 3)
flow.delayer.recorder.output_cycles == (2, 5)
flow.delayer.recorder.outstanding_history == (1, 1, 0, 1, 1, 0, 0)
flow.expander.recorder.input_cycles == (2, 5)
flow.expander.recorder.output_cycles == (3, 5, 6)
tuple(r.item.id for r in flow.expander.recorder.outputs) == (11, 12, 21)
tuple(r.item.name for r in flow.expander.recorder.outputs) == ("1.11", "1.12", "2.21")
tuple(r.item_name for r in flow.returner.recorder.inputs) == ("1.11", "1.12", "2.21")
flow.returner.recorder.input_cycles == (3, 5, 6)
flow.returner.recorder.output_cycles == (3, 5, 6)
tuple((r.cycle, r.item.amount) for r in flow.pool.recorder.outputs) == ((0, 2), (3, 1))
tuple((r.cycle, r.item.amount) for r in flow.pool.recorder.inputs) == ((3, 1), (5, 1), (6, 1))
flow.pool.credit_history == (0, 0, 0, 0, 0, 1, 2)
flow.pool.recorder.credit_history == (0, 0, 0, 0, 0, 1, 2)
flow.pool.available == 2
```

默认 Packet 和 Data 未显式传入 `name`，名称由 `id` 沿层级自动拼接：
`Packet(1)` 为 `1`，两个 Data 为 `1.11`、`1.12`；`Packet(2)` 为 `2`，其
Data 为 `2.21`。Expander 输出展开后的具名 Data 副本，名称在 CreditReturn
返还和 CreditPool 记录中保持不变。

## 默认激励与标签顺序

| 项目 | 默认值 | 说明 |
| --- | --- | --- |
| `DEFAULT_ITEMS` | packet1 + packet2（见下表） | 模块常量，也是模块级方便入口的默认激励。 |
| `initial_credits` | `2` | 传给 `CreditPool(self.env, initial_credits, ...)`。 |
| `delay_cycles` | `2` | 传给 Delayer，每个 Packet 固定延迟 2 cycle。 |
| `INTERMEDIATE_STORE_CAPACITY` | `1` | 三条 `connect(..., capacity=...)` 的共享 Store 容量。 |
| `DEFAULT_OUTPUT` | `Path("out/simple_dataflow.vcd")` | CLI 默认输出路径，与基类 `default_output` 一致。 |

| Packet | 子结构（括号内为 `cycles, credits`） | Packet `cycles` | 递归携带 Credit | 自动名称 |
| --- | --- | ---: | ---: | --- |
| `Packet(1)` | `Data(11, 1, 1)`、`Data(12, 2, 1)` | 1 | 2 | `1`，子 Data `1.11`、`1.12` |
| `Packet(2)` | `Data(21, 1, 1)` | 1 | 1 | `2`，子 Data `2.21` |

Sender 默认按 `carried_credits(item)` 对队头 Packet 递归求和并一次性申请：
`Packet(1)` 扣 2，`Packet(2)` 扣 1；Credit 不足时阻塞等待，不跳过队头。
Delayer 不传 `credits`，因此不启用自身返还通路，只记录逐 cycle outstanding。
Expander 对每个子结构先等待它自身的 `cycles`，然后每 cycle 最多输出一个
Data；CreditReturn 默认对每个 Data 调用 `pool.release(Data.credits)`，不加
超时也不在队列未满时延迟。

## 默认配置的预期时序

| Cycle | 事件 | 行末可用 Credit |
| ---: | --- | ---: |
| 0 | Sender 按 P1 的递归携带量扣除 2，把 P1 交给 Delayer；Delayer 接受并开始 2 cycle 延迟。 | 0 |
| 1 | P2 成为 Sender 队头（`sender.input` 在 cycle 1），需要 1 个 Credit，暂时等待；P1 仍在延迟。 | 0 |
| 2 | Delayer 输出 P1，Expander 接收 P1 并开始展开第一个子结构。 | 0 |
| 3 | Expander 输出 `Data(11)`，CreditReturn 同 cycle 返还 1；Sender 立即用这 1 个 Credit 发送 P2；Delayer 接收 P2。 | 0 |
| 5 | Expander 输出 `Data(12)`，CreditReturn 返还 1；Delayer 输出 P2 到 Expander。 | 1 |
| 6 | Expander 输出 `Data(21)`，CreditReturn 返还 1；终端输出汇点和池都立即接受。 | 2 |

Credit 守恒要点：共扣除 `2 + 1 = 3`，返还 `1 + 1 + 1 = 3`；结束时池回到
初始值 2。第二次扣除只能发生在 cycle 3 的首次返还之后，说明实际扣除了队头
Packet 的 Credit 总量，且没有在 Delayer 输出处提前或重复返还。

运行后 `flow.write_vcd()` 默认写出 `out/simple_dataflow.vcd`；VCD 顶层 scope
为 `sender`、`delayer`、`expander`、`credit_return`、`credit_pool`。每个
scope 有逐 cycle 的数字计数 `input`、`output` 和字符串信号
`input.name`、`output.name`；`delayer` 额外有 `outstanding`，`credit_pool`
额外有可用 Credit 数字信号 `credit`。默认波形共 22 个变量：12 个数字信号
（11 个计数或 outstanding 加 1 个池余额）和 10 个名称字符串信号。

- `delayer.outstanding` 在 cycle 0–6 为 `(1, 1, 0, 1, 1, 0, 0)`，终止时回 0。
- `credit_pool.credit` 在 cycle 0–6 为 `(0, 0, 0, 0, 0, 1, 2)`，终止的
  cycle 7 保持最终余额 2，宽度为 2 位。
- `sender.output.name` 在 cycle 0、3 分别为 `1`、`2`；
  `expander.output.name` 在 cycle 3、5、6 分别为 `1.11`、`1.12`、`2.21`；
  `credit_pool.output.name` 在 cycle 0 为 `credit.2`，cycle 3 为 `credit.1`。
- 未记录时数字为 0、名称字符串为 `-`；终止时计数与 outstanding 回 0、名称
  回 `-`，池余额保持终值。

更详细的 VCD 信号语义见 [dataflow_sim 的 VCD 波形](dataflow_sim_vcd.md)；
基类的继承、连接、生命周期与校验规则见
[dataflow_sim：通用 SimPy 数据流组件](dataflow_sim.md)。

## 便利入口与命令行

模块还保留两个便利函数，便于脚本和测试直接取得 `SimpleDataflow`：

```python
from scripts.simple_dataflow import build_simple_dataflow, run_simple_dataflow

flow = build_simple_dataflow()   # 返回未 build 的 SimpleDataflow，可自行 run
flow.run()

finished = run_simple_dataflow(items=None)  # 创建、run 并返回 SimpleDataflow
```

`build_simple_dataflow(...)` 只做构造，参数与 `SimpleDataflow` 一致；
`run_simple_dataflow(...)` 在其上调用 `.run()` 并返回实例。它们不是另一套
管理器，也没有 `SimpleTopology` 或 `Dataflow.topology`。推荐用法仍是直接继承
`Dataflow` 定义拓扑并调用 `run()`。

命令行从仓库根目录运行：

```powershell
.\.venv\Scripts\python.exe scripts\simple_dataflow.py
.\.venv\Scripts\python.exe scripts\simple_dataflow.py out\my-simple-dataflow.vcd
```

脚本通过 `SimpleDataflow().run()` 运行完整拓扑；默认写出
`out/simple_dataflow.vcd`，也可用位置参数指定输出路径。它会打印拓扑名、
`run()` 后的 sender/expander 输出 cycle、`pool.credit_history`、
`pool.available` 和 VCD 路径，退出码为 0。

## 测试

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_simple_dataflow.py tests\test_dataflow.py -q -W error
```

`tests/test_simple_dataflow.py` 覆盖继承式声明的构造与构建分离、重复 `run()`
幂等、`build()` 只被基类调用一次、三条共享 Store 容量为 1 且终端汇点无界、
基类 `data_components` 与 `intermediate_queues` 在构建前后的结果、默认时序
记录、Data/Packet 层级名称、Credit 扣除和返还金额、逐 cycle 余额时间线、
只在 Expander 输出处返还、最终回收全部 Credit、便利工厂，以及 CLI 写出带
各组件 scope、数字、名称和余额信号的 VCD。

`tests/test_dataflow.py` 覆盖 `Dataflow` 基类的继承方式、`build()` 只调用一次
并返回输入、`connect()` 参数校验、惰性准备与按需/幂等运行、自动导出、默认
名称与文件名、唯一 Sender、共享环境校验、拒绝已启动组件、非法输入/名称等。
