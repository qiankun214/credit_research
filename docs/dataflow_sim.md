# dataflow_sim：通用 SimPy 数据流组件

`dataflow_sim` 是在现有 `credit_sim` 之上新增的一层轻量封装，用 SimPy 把
数据流拆成可自由串接的组件：Sender、Delayer、Expander、CreditPool 和
CreditReturn。所有组件共享同一个 `simpy.Environment`，输入输出通过
`simpy.Store` 队列连接；每个组件内置 Recorder，分别记录入口、出口数据
结构及对应 cycle，`Record.item_name` 可读取内容名称。`Data`、`Packet`
按 `A.B.C` 路径生成自己的名称，VCD 导出用 `input.name`、`output.name`
字符串信号给出每个 cycle 当前的内容名称。
Delayer 还通过同一个 Recorder 记录从 cycle 0 开始、每个 cycle 一个的内部
outstanding 数值；CreditPool 也按 cycle 记录可用 Credit 数量，供 VCD 输出
`credit` 波形。每个组件初始化时必须提供一个非空 `name`，每条记录都会带上
产生它的组件名称。

该包是独立目录，不修改现有 `credit_sim` 代码与行为。其中 `CreditPool` 直接
继承 `credit_sim.credit.CreditPool`，复用原有的 Credit 准入、阻塞、容量和
`credit_history` 语义。

VCD 导出用法、信号取值和窗口约定见
[dataflow_sim 的 VCD 波形](dataflow_sim_vcd.md)。

## 高层入口：可继承的 Dataflow 基类

`Dataflow` 是一个类似 `torch.nn.Module` 的**拓扑基类**。子类负责声明拓扑和
输入，基类负责事务性工作：调用方只需创建子类、准备输入，再调用 `run()`。
下面的子类在 `__init__` 中声明组件，在 `build()` 中建立连接并返回输入序列：

```python
from dataflow_sim import CreditPool, CreditReturn, Data, Dataflow, Sender

class PassFlow(Dataflow):
    def __init__(self):
        super().__init__()
        self.pool = CreditPool(self.env, 1, name="pool")
        self.sender = Sender(self.env, credits=self.pool, name="sender")
        self.returner = CreditReturn(self.env, self.pool, name="returner")

    def build(self):
        self.connect(self.sender, self.returner, capacity=1)
        return (Data("payload", cycles=1, credits=1),)

flow = PassFlow()        # 只声明组件；尚未连接、尚未绑定输入、尚未运行
flow.run()               # 调用一次 build，绑定输入、启动全部组件并运行
flow.write_vcd("out/pass_flow.vcd")
```

- `Dataflow(*, env=None, name=None)` 创建或接收共享环境，保存为 `self.env`；
  子类必须在自己的 `__init__` 开头调用 `super().__init__()`。`name` 省略时
  取具体类名的 snake_case（`PassFlow` → `"pass_flow"`，`SimpleDataflow` →
  `"simple_dataflow"`，基类本身为 `"dataflow"`）；非空字符串且不能含空白，
  否则抛 `ValueError`。它是管理对象的名字和默认 VCD 文件名来源，不重命名
  组件。
- 子类在 `__init__` 中创建组件并直接挂为实例属性；`components` 属性按属性
  插入顺序去重收集所有 `Sender`、`Delayer`、`Expander`、`CreditReturn` 和
  `CreditPool`。因此要把组件按期望的 VCD scope 顺序赋值（例如先
  `self.sender = ...` 再 `self.pool = ...`）；放进局部变量或列表不会被发现。
- 通用拓扑查询属性（均为只读 tuple，不修改状态）：
  `data_components` 返回 `components` 中排除 `CreditPool` 的可运行数据
  组件，保持属性声明顺序；它不承诺这些组件构成单一路径。`intermediate_queues`
  即时扫描当前同时被某个组件的 `output_queue` 与某个组件的 `input_queue`
  引用的共享 Store，按组件声明顺序去重返回；终端出口（没有下游组件消费）
  不在其中，尚未连接时通常为空 tuple。由于是即时扫描，在 `build()` 之前
  手动调用 `connect()` 建立的共享队列也会立即反映。这两个查询接口由基类
  统一提供，具体拓扑子类不需要定义专属别名。
- `build(self)` 接收一个参数 `self`，必须由子类重写；它定义连接并 **return**
  输入序列（`Packet`/`Data` 序列）。基类本身直接调用 `build` 会抛
  `NotImplementedError`。`build` 由基类在首次需要时自动调用一次，不会在
  `__init__` 时调用，也不应在子类构造时自行调用。
- `connect(upstream, downstream, *, capacity=None)` 创建一个新的
  `simpy.Store(self.env, capacity=...)`，同时赋给 `upstream.output_queue` 和
  `downstream.input_queue` 并返回它；`capacity=None` 无界，正整数为有界容量。
  两个组件必须分别带 `output_queue`、`input_queue`，否则抛 `TypeError`；
  非正或非整数的容量抛 `ValueError`；已 `start()` 后不能再连接。也可以在
  `build` 中用同一个 `simpy.Store` 直接赋值给两端。
- 首次 `start()`/`run()`/`to_vcd()`/`write_vcd()` 触发 `build`：基类把返回值
  快照为不可变 tuple 保存到 `items`，并调用唯一 `Sender.set_items(items)`。
  非法输入抛 `TypeError`（`build() must return a sequence of Packet or Data`）。
  组件必须全部共享 `self.env`，且恰好包含一个 `Sender`，否则抛
  `ValueError`；`build` 前已有组件被手动启动、或某次 `build` 后再次发现
  已启动组件，抛 `RuntimeError`。`build` 本身抛出的异常直接向外传播。
- `start()` 启动全部带 `.start()` 的组件（无 `.start()` 的 CreditPool 跳过）
  并返回 `self`；重复调用抛 `RuntimeError("Dataflow has already been started")`。
  `run()` 如尚未 `start` 会先调用它，再 `env.run()` 并返回 `self`；重复
  `run()` 不会重复启动或重复记录。`start()` 之后可直接操作 `flow.env` 分步
  推进；调用 `run()` 完成手动运行。状态由 `built`、`started`、`has_run`
  只读属性给出，`items`、`components`、`data_components`、
  `intermediate_queues` 为只读视图。
- `to_vcd()` 返回 VCD 文本；`write_vcd(destination=None)` 返回写出的 `Path`，
  省略时为 `default_output` 即 `out/<name>.vcd`。两者若尚未运行会先自动
  `run()`，再投影 `self.components`。需要自定义导出窗口或只导出部分组件时，
  可直接调用底层 `dataflow_sim.to_vcd` / `write_vcd`。`__repr__` 给出类名、
  `name`、组件数量及 `built`/`started`/`has_run` 状态。

`scripts/simple_dataflow.py` 提供完整的继承示例 `SimpleDataflow(Dataflow)`：
它在 `__init__` 中声明 Credit 池、Sender、Delayer、Expander、CreditReturn，
在 `build()` 中用 `connect` 创建三条容量为 1 的 Store 并返回输入序列。
`build_simple_dataflow(...)` 只是返回未准备的 `SimpleDataflow` 实例的便利
函数，`run_simple_dataflow(items=None)` 则创建、运行并返回 `SimpleDataflow`。
默认激励、时序与命令行示例见 [simple_dataflow](simple_dataflow.md)。下面的
章节说明底层组件语义。

## 1. 数据结构

```python
from dataflow_sim import Credit, Data, Packet, carried_credits

leaf = Data("d0", cycles=2, credits=1)
nested = Packet("sub", (Data("d1", credits=2),), cycles=3)
root = Packet("root", (nested, leaf))

print(root.name, root.children[0].name, root.children[0].children[0].name)
# root root.sub root.sub.d1
print(root.children[1].name)  # root.d0
```

三个实体都是冻结数据类，构造后不可修改。

| 类型 | 字段 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `Data(id, cycles=1, credits=1, *, name="")` | `id: int \| str` | 必填 | 叶子数据结构。`cycles` 是当前层输出它所需的 cycle 数，正整数；`credits` 是携带的 Credit 数，非负整数。`name` 是仅限关键字的名称，省略时取 `str(id)`。 |
| `Packet(id, children=(), cycles=1, *, name="")` | `id: int \| str` | 必填 | 可嵌套容器；`children` 可包含低层 `Packet` 或 `Data`，构造时转为 tuple，非法子元素抛 `TypeError`。`cycles` 是它在父层被输出时所需的 cycle 数，正整数。`name` 省略时取 `str(id)`，并作为子结构名称的前缀。 |
| `Credit(amount=1)` | `amount: int` | `1` | 仅表示 Credit 返还数量的消息，`amount` 为非负整数；`credits` 属性是 `amount` 的别名，`name` 属性恒为 `credit.<amount>`。 |

`Packet.credits` 是所有后代 `Data.credits` 的递归总和，是只读属性。空 Packet
的携带量为 0。

名称按所属层级用点拼接：顶层结构为 A，直接子结构为 `A.B`，再下一层为
`A.B.C`。Packet 构造时会把每个子结构替换为字段相同、名称加上父前缀的等价
副本，所以原始子对象不会被修改；`Packet` 和 `Data` 的相等性与哈希都不比较
`name`。名称必须是非空字符串且不含空白字符，否则抛 `ValueError`。空
Packet 没有子结构，因此也没有更深层的名称。

`carried_credits(item)` 读取任意对象上非负整数 `credits` 属性；`Data`、
`Packet`、`Credit` 都满足。其他对象若缺少合法 `credits`，该函数抛
`TypeError`。

`cycles` 属于「上一层输出这个结构时」的耗时：`Sender` 总是每 cycle 最多输出
一个配置项，不读取该项的 `cycles`；`Expander` 也不消耗最外层输入 Packet
自身的 `cycles`。`cycles` 只在结构作为另一组件的输入，由 Delayer 控制入口
间隔或由 Expander 决定输出间隔时生效。

## 2. Recorder

每个组件有 `.recorder` 属性，并提供拼写兼容别名 `.recoder`。二者是同一个
对象。

```python
from dataflow_sim import Record, Recorder, Recoder

recorder = Recorder("example")
recorder.record_input(0, leaf)
recorder.record_output(2, leaf)
recorder.record_outstanding(0, 0)
recorder.record_outstanding(2, 1)
recorder.record_credit(0, 2)
recorder.record_credit(2, 1)

print(recorder.inputs)          # (Record(cycle=0, item=leaf, name='example'),)
print(recorder.inputs[0].item_name)  # 'd0'
print(recorder.outputs)         # (Record(cycle=2, item=leaf, name='example'),)
print(recorder.input_cycles)    # (0,)
print(recorder.output_cycles)   # (2,)
print(recorder.input_names)     # ('example',)
print(recorder.output_names)    # ('example',)
print(recorder.outstanding_history)  # (0, 0, 1)
print(recorder.outstanding_names)    # ('example', 'example', 'example')
print(recorder.credit_history)       # (2, 2, 1)
print(recorder.credit_names)         # ('example', 'example', 'example')
recorder.clear()
```

- `Recorder` 的输入、输出按发生顺序保存 `Record(cycle, item, name)`；对外
  返回不可变 tuple。`Recoder` 是 `Recorder` 的别名，`Record` 也是公共导出。
   每条记录的 `name` 默认取 Recorder 自己的名字，组件写入时则显式传组件
   实例的 `.name`。`Record.item` 是记录到的完整内容；只读属性
   `Record.item_name` 返回该内容自己的名称（如 `1.11` 或
   `credit.2`），对 outstanding 数值或无名称对象返回 `None`。它与组件名
   字段 `Record.name` 是两个独立概念。
- `record_input(cycle, item, *, name=None)` 记录入口数据结构；
  `record_output(cycle, item, *, name=None)` 记录出口数据结构。省略 `name`
  时使用 Recorder 自己的名字，也可按次覆盖。`input_cycles`、`output_cycles`
  只返回 cycle，`input_names`、`output_names` 只返回记录名。
- `record_outstanding(cycle, value, *, name=None)` 提交指定 cycle 的内部
  outstanding 数值；`record_credit(cycle, value, *, name=None)` 提交该 cycle
  的可用 Credit 数量。两条数值时间线相互独立，但规则相同：从 cycle 0 起
  每个 cycle 恰好一条记录；同一 cycle 再次提交会覆盖它的值和名称；提交更后
  的 cycle 时，中间空缺 cycle 沿用上一条记录的值和名称；第一次提交之前的
  空缺 cycle 取 0。`cycle` 和 `value` 必须是非负整数（布尔值不算整数），
  否则抛 `ValueError`（outstanding 与 credit 分别出现在错误信息中）。
- `outstanding_records`（别名 `outstanding`）返回带组件名的
  `Record(cycle, item=数值, name)` tuple；`outstanding_history` 只返回按
  cycle 排列的数值，`outstanding_cycles`、`outstanding_names` 返回对应
  cycle 和名称。它们与 `inputs`、`outputs` 是三条独立的时间线。
- `credits`（别名 `credit_records`）返回 Credit 时间线的
  `Record(cycle, item=可用数量, name)` tuple；`credit_history` 返回按 cycle
  排列的可用数量，`credit_cycles`、`credit_names` 返回对应 cycle 和名称。
- 组件和 CreditPool 会把自身的 `env.now`（向下的整数 cycle）绑定给
  Recorder。已提交过 outstanding 或 credit 的 Recorder 在读取对应属性时，
  会用最后一条记录的值和名称补齐从上次提交到当前 cycle 之间未变化的周期；
  因此 `env.run()` 结束后能读到最后活动 cycle 到仿真结束 cycle 的完整序列。
  独立创建的 Recorder 默认没有时钟，只返回显式提交覆盖到的 cycle；可调用
  `bind_clock(clock)` 绑定一个返回非负整数的只读周期源。
- `clear()` 清空输入、输出、outstanding 和 credit 四类记录，可继续复用同一个
  Recorder（时钟绑定保留）。
- 组件可用 `recorder=...` 注入自定义 Recorder，默认各自以组件 `name` 新建
  一个。即使注入的 Recorder 自身名字不同，组件写入的记录仍以组件 `.name`
  为准。若多个 Delayer 共享同一个 Recorder，它们会写入同一条 outstanding
  时间线并以后写入为准；多个 CreditPool 共享同一个 Recorder 也会写入同一条
  credit 时间线并以后写入为准。需要分别保留时应各传独立的 Recorder。

各组件记录的边界如下；记录时刻均为对应 SimPy 事件真正完成后的 cycle：

| 组件 | `inputs` | `outputs` |
| --- | --- | --- |
| `Sender` | 配置项成为待发送队头时（可能早于拿到 Credit、成功入队） | 成功 `put` 到 `output_queue` 时 |
| `Delayer` | 在输入间隔允许后成功从 `input_queue` 取到数据时 | 延迟结束、轮到输出且成功 `put` 时 |
| `Expander` | 成功从 `input_queue` 收到顶层 Packet 时 | 某个子结构等待完自身 `cycles` 且成功 `put` 时 |
| `CreditPool` | Credit 成功返还进池时，item 为 `Credit(amount)` | Credit 成功从池中授予时，item 为 `Credit(amount)` |
| `CreditReturn` | 从 `input_queue` 取到数据时 | 返还完成并成功 `put` 到 `output_queue` 时 |

Recorder 记录的是数据结构对象本身，不展开 Credit 数值。Credit 的授予和返还
数量由 `CreditPool.recorder` 中的 `Credit(amount)` 记录；需要核对 Credit
守恒时同时查看池的 `recorder` 和 `credit_history`。
Delayer 还会把每 cycle 的 outstanding 数值作为 `Record.item` 写入独立的
`outstanding` 时间线，不混入 `inputs` 或 `outputs`。
CreditPool 还会把每 cycle 的可用 Credit 数量写入独立的 `credit` 时间线；
同一 cycle 内多次余额变化只保留最终值，空闲 cycle 沿用上一 cycle 的余额。

## 3. 组件语义

所有组件构造函数的 `name` 都是必填关键字参数，且必须是非空、非全空白字符串，
否则抛 `ValueError`；缺少该参数时 Python 抛 `TypeError`。实例通过 `.name`
暴露该名称，其所有输入、输出记录的 `Record.name` 都等于这个名称。

### 3.1 Sender

```python
Sender(env, items=None, credits=None, *, name, credit_cost=None,
       recorder=None, output_queue=None)
```

`items` 是按序发送的输入序列，元素可以是 `Packet` 或 `Data`；`credits`
必须是 CreditPool 实例。也可省略 `items`，在启动前调用
`set_items(items)` 配置或替换序列；`Dataflow` 首次准备子类时，正是把
`build()` 的返回值通过 `set_items` 绑定到 Sender。`items` 属性返回当前
配置的不可变 tuple（未配置时为 `()`）。未配置输入就调用 `start()`、或
启动后再调用 `set_items()` 都抛 `RuntimeError`。字符串、字节或非序列的
`items` 抛 `TypeError`。

配置后按顺序每个 cycle 最多输出一个元素：

1. 元素成为队头时记录输入。
2. 默认用 `carried_credits(item)` 计算要扣除的 Credit（Packet 为递归总和）；
   可用 `credit_cost(item)` 覆盖。`0` 不申请 Credit。
3. 需要时先 `yield credits.acquire(cost)`，不足则等待；随后
   `yield output_queue.put(item)`，下游队列满也会等待。
4. 成功入队后记录输出；若不是最后一个元素，再等待 1 cycle 才处理下一项。

因此，在没有 Credit 等待和背压时，相邻输出的 cycle 相差 1；有等待时，
输出时刻和后续输入时刻都顺延。

### 3.2 Delayer

```python
Delayer(env, delay_cycles, *, name, credits=None, outstanding_limit=None,
        refund_delay_cycles=0, refund_amount=None, interval_getter=None,
        recorder=None, input_queue=None, output_queue=None)
```

对每个接收到的数据独立延迟 `delay_cycles` 个 cycle 后转发；不限制数据类型，
原样传递。

- **入口节拍**：在 cycle `t` 接收一个元素后，下一个元素最早在
  `t + interval` 才可进入，其中 `interval` 默认取该元素的 `cycles` 属性，
  没有 `cycles` 属性的对象按 1 处理（例如 `Credit`）。`interval_getter`
  可自定义取值函数；运行期取值必须是正整数，否则抛 `ValueError`。元素
  提前到达输入队列不会提前被接收。
- **延迟与转发**：接收时立即启动该元素的延迟任务；延迟结束的元素进入内部
  FIFO，由单独的转发者按接收顺序输出，每个 cycle 最多输出一个。输出
  `put` 遇到下游容量不足时等待，输出记录取实际成功入队的 cycle。
- **Outstanding 限制**：`outstanding_limit` 可限制同时停留在 Delayer 内的
  元素数量，默认 `None` 表示不限制，有限值必须是正整数。outstanding 指
  已从 `input_queue` 取出并记录输入、但尚未成功写入 `output_queue` 的元素：
  包括正在延迟、等待输出节拍或阻塞在输出 `put` 上的元素；仍留在
  `input_queue` 中等待的元素不计入。达到上限后接收者不再从输入队列取新
  元素，直到某次输出 `put` 成功释放一个名额；释放后仍需满足入口节拍。
  `.outstanding` 只读属性返回当前计数，`.outstanding_limit` 返回配置的上限。
  该限制只约束数据接收路径，不阻塞已接收元素的 Credit 返还任务。
- **每周期 outstanding 记录**：构造时以当前 cycle 的数值 0 起始；每次接收
  使计数加 1，每次成功写入 `output_queue` 使计数减 1，随后立即向同一个
  Recorder 提交当前 cycle 的最新数值。同一 cycle 内多次变化只保留最后一次
  提交；没有变化的周期、空闲周期和仿真尾部自动沿用最后数值。因此运行结束
  后 `delayer.recorder.outstanding_history[c]` 就是 cycle `c` 的
  outstanding（从 cycle 0 开始，到 `int(env.now)` 结束）。运行中查询是当前
  已提交的最新值，同一 cycle 的后续变化仍会覆盖它。
  `outstanding_records`（别名 `outstanding`）给出
  `Record(cycle, item=数值, name=delayer.name)`，`outstanding_cycles`、
  `outstanding_names` 分别给出周期和名称。该记录与
  `outstanding_limit` 无关：不设置上限时也会记录。
- **可选 Credit 返还**：只有传入 `credits=pool` 才启动返还通路。设置
  `refund_delay_cycles` 或非 `None` 的 `refund_amount` 而没有传入
  `credits` 会抛 `ValueError`。每个被接收的元素有一条独立返还任务：
  从接收 cycle 起等待 `refund_delay_cycles`，然后向池 `release` 返还量。
  返还量默认是 `carried_credits(item)`；`refund_amount` 可为固定非负整数，
  或接收元素的回调函数（例如按各层协议计算超额部分），非法数量抛
  `ValueError`；数量为 0 时不调用 `release`。
- 返还不等待 `delay_cycles` 的数据转发，也不被输出队列背压阻塞，行为与现有
  `credit_sim` 中间层的独立返还通路一致。`pool.release` 本身仍遵守原有
  `CreditPool` 语义：池已达容量时该次返还等待容量，因此此时返还记录可能
  晚于目标时刻。

`delay_cycles`、`refund_delay_cycles` 为非负整数，`delay_cycles=0` 合法；
`outstanding_limit` 必须为 `None` 或正整数，0、负数、布尔值和非整数都会
抛 `ValueError`。返还通路只影响 CreditPool，不改变被转发的内容或顺序。

### 3.3 Expander

```python
Expander(env, *, name, recursive=True, recorder=None,
         input_queue=None, output_queue=None)
```

将 Packet 拆分为低层 Packet 或 Data，每个 cycle 最多输出一个子数据结构。
顶层输入必须是 `Packet`，否则运行期抛 `TypeError`。

Children 按声明顺序处理，每个 child 都先等待它自己的 `cycles`：

- `recursive=True`（默认）：若 child 仍是 `Packet`，在等待该 Packet 的
  `cycles` 之后继续递归展开；因此嵌套 Packet 的自身耗时和其中每个后代的
  耗时都会逐层计入，最终输出全部是 `Data` 叶子。输出顺序为深度优先的
  children 顺序；记录输入的是顶层 Packet，输出记录的是每个叶子，中间层
  Packet 不单独记为输出。
- `recursive=False`：只拆当前一层。等待 child 的 `cycles` 后直接输出该
  child；若 child 是 Packet，则原样转发，不递归。

由于每个结构的 `cycles >= 1`，输出天然每 cycle 至多一个；成功 `put` 的
cycle 才记为输出 cycle。默认参数构建的 Expander 可直接串联：前一级展开
所得的子 Packet 进入后一级继续展开，直到全部为 Data。

### 3.4 CreditPool

```python
CreditPool(env, initial_credits, *, name, recorder=None)
```

`CreditPool` 是 `credit_sim.credit.CreditPool` 的子类，构造时同样调用原类
建立容量为 `initial_credits` 的容器，因此：

- `available`、`credit_history` 语义与原来一致；`credit_history[i]` 是
  cycle `i` 结束时余额，按需补齐。
- `acquire(amount)` 在池中余额不足时阻塞，成功时作为组件 `output` 记录
  `Credit(amount)`；`release(amount)` 在返还后超出容量时阻塞，成功时作为
  组件 `input` 记录 `Credit(amount)`。记录发生在对应事件真正触发时，等待
  不成立时不产生记录。
- 每次成功授予或返还、基类余额更新后，包装层都把该 cycle 的最终
  `available` 写入 `recorder.credit_history`；构造时先提交当前 cycle 的初始
  余额，同一 cycle 多次变化只保留最后一次。Recorder 绑定了环境时钟，读到
  `env.run()` 结束时会把空闲尾部补齐。常规仿真中
  `pool.recorder.credit_history` 与 `pool.credit_history` 的逐 cycle 余额一致。

原有属性、方法与异常校验都保留；它用于给 Sender 扣除 Credit、给 Delayer
或 CreditReturn 返还 Credit。

### 3.5 CreditReturn

```python
CreditReturn(env, credits, *, name, amount_getter=None,
             recorder=None, input_queue=None, output_queue=None)
```

只做 Credit 返还并透传原数据，不添加超时：

1. 从输入队列取到结构，记录输入。
2. 默认用 `carried_credits(item)` 取返还量（`Credit` 取 `amount`，`Data` 取
   `credits`，`Packet` 取递归总和），可用 `amount_getter(item)` 覆盖；非法
   数量抛 `ValueError`。数量大于 0 时 `yield credits.release(amount)`。
3. `yield output_queue.put(item)`，成功后记录输出；结构对象保持不变。

输入/输出之间没有 `env.timeout`。在默认无界队列且 CreditPool 未满时，一个
元素的入口和出口记录在同一 cycle；若 `release` 因池满阻塞，或 `output_queue`
容量不足阻塞，时间会花在这次等待上，记录取实际完成的 cycle。

## 4. 队列、连接与生命周期

- 每个组件持有 `env`、`name`、`recorder`/`recoder`、`input_queue`（Sender 除外）、
  `output_queue`。默认都是无界 `simpy.Store(env)`；可用 `input_queue=`、
  `output_queue=` 换成有界 Store 或其他兼容队列，以观察背压。
- `Dataflow.connect(upstream, downstream, *, capacity=None)` 会创建新的共享
  Store 并同时赋给 `upstream.output_queue` 和 `downstream.input_queue`；
  `capacity=None` 无界，正整数为有界容量。也可以手工创建同一个
  `simpy.Store` 并将其赋给双方。全部组件必须共享同一个 `simpy.Environment`。
- 继承示例 `SimpleDataflow.build()` 用 `connect` 把三条组件间链路
  （Sender→Delayer、Delayer→Expander、Expander→CreditReturn）的共享 Store
  容量统一设为 1；CreditReturn 的终端 `output_queue` 不是中间链路，保持无界。
- 所有组件用 `start()` 启动，每个实例只能启动一次，重复调用抛
  `RuntimeError`；`started` 可查询状态。`Sender`、`Expander`、`CreditReturn`
  的 `start()` 返回其主 `simpy.Process`；`Delayer` 额外启动独立转发者，
  `start()` 返回接收进程。
- 组件是单服务者模型：`Sender`、`Expander`、`CreditReturn` 串行处理；
  `Delayer` 的接收节拍、各元素的延迟转发与返还任务相互独立（除各自对池或
  输出队列的正常等待）。

## 5. 完整示例

下面的四组件链与 `tests/test_dataflow_sim.py` 的集成测试一致，初始 Credit
为 2，不经 Delayer 返还，由 CreditReturn 在 Data 到达时各返还 1：

```python
import simpy

from dataflow_sim import CreditPool, CreditReturn, Data, Delayer, Expander
from dataflow_sim import Packet, Sender

env = simpy.Environment()
pool = CreditPool(env, 2, name="credit_pool")
items = (
    Packet(
        1,
        (Data(11, cycles=1, credits=1), Data(12, cycles=2, credits=1)),
        cycles=1,
    ),
    Packet(2, (Data(21, cycles=1, credits=1),), cycles=1),
)

sender = Sender(env, items, pool, name="sender")
delayer = Delayer(env, 2, name="delayer", input_queue=sender.output_queue)
expander = Expander(env, name="expander", input_queue=delayer.output_queue)
returner = CreditReturn(
    env, pool, name="credit_return", input_queue=expander.output_queue
)

for component in (sender, delayer, expander, returner):
    component.start()
env.run()

print(sender.recorder.input_cycles)       # (0, 1)
print(sender.recorder.output_cycles)      # (0, 3)
print(sender.recorder.input_names)        # ('sender', 'sender')
print(delayer.recorder.input_cycles)      # (0, 3)
print(delayer.recorder.output_cycles)     # (2, 5)
print(delayer.recorder.outstanding_history)  # (1, 1, 0, 1, 1, 0, 0)
print(expander.recorder.input_cycles)     # (2, 5)
print(expander.recorder.output_cycles)    # (3, 5, 6)
print(returner.recorder.input_cycles)     # (3, 5, 6)
print(returner.recorder.output_cycles)    # (3, 5, 6)
print([r.item.id for r in expander.recorder.outputs])  # [11, 12, 21]
print([r.item.name for r in expander.recorder.outputs])  # ['1.11', '1.12', '2.21']
print(expander.recorder.output_names)     # ('expander', 'expander', 'expander')
print(pool.recorder.output_names)         # ('credit_pool', 'credit_pool')
print(pool.available)                     # 2
print(pool.credit_history)                # (0, 0, 0, 0, 0, 1, 2)
print(pool.recorder.credit_history)       # (0, 0, 0, 0, 0, 1, 2)
```

时序要点：

- t=0：Sender 扣 2 个 Credit 发出第一个 Packet；Delayer 收到并启动 2 cycle
  延迟。
- t=3：Expander 产出第一个 Data 并立即交给 CreditReturn；CreditReturn
  返还 1，Sender 获得 Credit 后在同一 cycle 发出第二个 Packet。
- t=2、5：Delayer 分别输出两个 Packet；t=6 所有 Data 展开并返还完毕，
  Credit 回到 2。

## 6. 测试

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_dataflow.py tests/test_dataflow_sim.py tests/test_dataflow_vcd.py tests/test_simple_dataflow.py -q -W error
```

测试覆盖数据结构与不可变性、层级名称生成/校验、Recorder 边界与名称及
内容名记录、outstanding 与 credit 时间线的空缺补齐/同周期覆盖/非法值、
组件必填非空名称、
Sender 的 Credit 等待/输出背压、
Delayer 的逐输入间隔/任意类型透传/独立返还/outstanding 限制及其与输出
背压、返还通路的独立性/每周期 outstanding 记录（含空闲、尾部、注入
Recorder 与组件名）、Expander 的单层与递归展开/背压、CreditPool 原有
余额与记录语义、CreditReturn 的同周期返还与自定义数量，以及四组件级联的
Credit 守恒与逐步 cycle 记录。`tests/test_dataflow.py` 另行覆盖 `Dataflow`
基类的继承方式、`build()` 只调用一次并返回输入、`connect()`、按需/幂等
运行、自动导出、默认名与文件名、恰好一个 Sender、共享环境校验、拒绝已启动
组件、非法 build 返回/名称/容量、通用拓扑查询（`data_components` 过滤
CreditPool、`intermediate_queues` 按当前共享关系去重且不含终端出口），以及
顶层包导出；`tests/test_simple_dataflow.py` 覆盖 `SimpleDataflow` 子类声明与
构建分离、共享有界 Store、基类通用查询属性、便利工厂、默认运行入口及命令
行导出。
