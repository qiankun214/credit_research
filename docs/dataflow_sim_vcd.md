# dataflow_sim 的 VCD 波形

`dataflow_sim.vcd` 参考 `credit_sim/vcd.py` 的导出方式，把已完成仿真中的
Recorder 记录直接投影为 VCD。生成器不重新调度事件，也不重新计算 Credit。
每个传入的组件对应一个 VCD scope。除 `input`、`output` 计数、有记录时的
`outstanding` 余额和 `credit` 余额外，每个组件还有 `input.name`、
`output.name` 两个字符串信号，直接给出该 cycle 入口、出口的内容名称。
完整信号名形如 `sender.input.name`、`delayer.output.name`、
`delayer.outstanding`、`credit_pool.credit`；内容名称作为信号值出现，
例如 `expander` scope 的 `output.name` 在某个 cycle 可以取值 `1.11` 或
`credit.2`。

## 使用

`dataflow_sim.Dataflow` 是可继承的拓扑基类：子类在 `__init__` 中声明组件，
在 `build()` 中连接并返回输入序列；调用继承的 `run()` 后，可直接调用
`flow.write_vcd("out/wave.vcd")`（或 `flow.to_vcd()`）。基类会在尚未运行时
自动准备、启动并运行到结束，再按下面的规则投影所有组件。下面的低层示例
展示不继承 `Dataflow` 时如何手动组装、运行并导出。

```python
import simpy

from dataflow_sim import (
    CreditPool,
    CreditReturn,
    Data,
    Delayer,
    Expander,
    Packet,
    Sender,
    to_vcd,
    write_vcd,
)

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

components = (sender, delayer, expander, returner, pool)
text = to_vcd(components)  # UTF-8 文本，LF 换行
path = write_vcd(components, "out/dataflow-example.vcd")  # 返回 Path
```

`write_vcd` 返回写出的 `Path`，在渲染成功后创建缺失的父目录，以 UTF-8
写出、不带 BOM、统一 LF。生成器复用现有 PyVCD 依赖，导入名为 `vcd`。
与 credit VCD 一样，当前只导出 VCD，不生成 FST 或查看器布局文件。

## 信号与取值

组件记录在时间和组件名之外还保存完整内容 `Record.item` 及其名称
`Record.item_name`。VCD 在两类信号中呈现内容：聚合的 `input`、`output`
数字计数，以及直接携带当前内容名称的字符串信号 `input.name`、
`output.name`。`Data`、`Packet` 的名称是 `A.B.C` 路径，`Credit` 的名称
是 `credit.<amount>`；没有名称的任意对象显示为 `<unnamed>`。

| 完整信号名 | 是否有信号 | 每个 cycle 的值 | 类型与位宽 |
| --- | --- | --- | --- |
| `组件名.input` | 每个组件都有 | 该 Recorder 在当 cycle 记录、且 `Record.name` 等于组件名的入口条数。可以大于 1。 | 数字 wire；本次窗口最大计数的最小无符号位数，至少 1 位。 |
| `组件名.input.name` | 每个组件都有 | 当 cycle 的入口内容名称：一条具名记录取其 `Record.item_name`；同一 cycle 多条记录按记录顺序用 `,` 连接，重复名称不去重；无记录为 `-`；未命名内容为 `<unnamed>`。 | VCD `string`，声明为 `$var string 1 ...`。 |
| `组件名.output` | 每个组件都有 | 同样口径的出口记录条数。 | 数字 wire；同样由最大计数决定。 |
| `组件名.output.name` | 每个组件都有 | 与 `input.name` 相同的规则，取当 cycle 的出口内容名称。 | VCD `string`。 |
| `组件名.outstanding` | 只有 Recorder 有 outstanding 时间线时声明；例如 Delayer。 | 直接取每 cycle 的内部 outstanding 数值。 | 数字 wire；本次窗口最大数值的最小无符号位数，至少 1 位。 |
| `组件名.credit` | 只有 Recorder 有 credit 时间线时声明；组件导出时即 `CreditPool` 的 `credit_pool.credit`。 | 直接取每 cycle 的可用 Credit 数量；同一 cycle 的余额变化只显示最终值，空闲 cycle 沿用上一 cycle 的余额。 | 数字 wire；本次窗口最大数值的最小无符号位数，至少 1 位。 |

例如 CreditPool 同一 cycle 有两条输出记录 `Credit(2)`、`Credit(1)` 时，
`credit_pool.output` 的值是 2，`credit_pool.output.name` 的值是
`credit.2,credit.1`。`Record.name` 由组件写入时已经固定为组件的 `.name`，
因此注入一个名字不同的外部 Recorder 也不会改变 scope 名。没有记录的已
传入组件仍会声明 `input.name`、`output.name` 并保持 `-`，数字计数保持 0。

`input.name`、`output.name` 是 scope 内固定的变量名，每个组件都会有，
不会按内容名动态声明信号。内容名称是字符串信号的值，因此像 `1.11` 这样
的 `A.B.C` 路径只表示 `Packet` 与 `Data` 的层级，不会把点分名称再建成
VCD 子 scope。`Packet` 和 `Data` 的自动名称分别来自层级路径和自身 `id`；
例如顶层 `Packet(1, ...)` 下的两个 `Data(11)`、`Data(12)` 名为 `1.11`、
`1.12`，嵌套 Packet 继续在路径中加点。

`to_vcd` 接受组件实例、单个组件、单个 Recorder，或它们的可迭代对象：

- 组件以自身的 `.name` 作为 scope，并读取 `.recorder` 和可选的 `.env`。
  同名组件重复传入会抛 `ValueError`。
- 直接传入裸 Recorder 时，按记录上的 `Record.name` 分组为多个 scope；
  如果 Recorder 没有任何记录，则使用 `Recorder.name`。空名称会报错。
- 组件名和用于导出的 Recorder 名称必须是非空字符串，且不能含空白字符，
  否则抛 `ValueError`。PyVCD 会把 scope 中的点解释为嵌套 scope，但最终
  拼接出的完整信号名不变。
- 参与导出的内容若带有字符串 `name`，该名称不能含空白字符，否则抛
  `ValueError`；空名称或没有字符串 `name` 属性的任意对象视为未命名内容，
  计入聚合计数，名称信号显示 `<unnamed>`。`Data`、`Packet` 构造时已经
  保证名称非空且不含空白，`Credit` 的名称由 `credit.<amount>` 自动生成。
- 同一个 Recorder 的 outstanding 或 credit 时间线若混合了多个名称，无法
  再按组件拆分。直接从裸 Recorder 导出，或用共享该 Recorder 的组件导出，
  都会抛含 `shared Recorder` 的 `ValueError`；每个组件应使用自己的
  Recorder。

## 时间轴与窗口

- 一个整数 tick 是一个抽象 cycle，`$timescale 1ns` 只是名义刻度。
  cycle `t` 对应半开区间 `[t, t + 1)`，波形从 t=0 开始。
- `input`、`output` 是每个 cycle 的记录条数。某 cycle 没有对应记录即为 0，
  所以默认波形是离散的计数阶梯，不是只在有效事件处拉高的 `valid`。
  `input.name`、`output.name` 是字符串信号：有记录时显示当 cycle 的名称，
  无记录时为 `-`；它们不跨 cycle 保持上一个名称。
- `outstanding` 是 Recorder 已经补齐的逐 cycle 序列，取值非负整数。
  它在每个 cycle 都保持有效，不受 `input`、`output` 计数归零的影响。
- `credit` 是 CreditPool 绑定的 Recorder 补齐的逐 cycle 可用 Credit 序列，
  取值非负整数。Recorder 在初始化和每次成功授予/返还并更新余额后提交当前
  cycle 的最终值；窗口末端与终止状态都保持该值，不归零。
- `end_cycle` 省略时，默认取「所有已记录 cycle 的最大值」与「传入组件
  `env.now` 最大值」中的较大者；只有裸 Recorder 时取记录最大值。空
  Recorder 默认到 cycle 0。
- 显式传入 `end_cycle` 时，它必须是非负整数（布尔值、浮点数和字符串都
  不接受），并且覆盖全部已记录 cycle（包括 outstanding 和 credit 的最后
  一个 cycle）。窗口不足抛 `ValueError`；窗口更长时，输入/输出在无记录
  cycle 为 0，名称信号为 `-`，outstanding 与 credit 保持已记录的最后值。
- 生成器在 `end_cycle + 1` 写入终止状态：`input`、`output` 计数归零，
  `input.name`、`output.name` 回到 `-`，`outstanding` 与 `credit` 保持窗口
  结束时的值，然后调用 `writer.close()`。
  PyVCD 只写实际发生变化的赋值及对应 `#t`，所以若终止时全部值已经等于
  终止状态，文件中可以没有 `# (end_cycle + 1)`；这与 credit VCD 的表示
  规则一致。任意时刻读取时，沿用该时刻之前最后一次赋值。

## 集成示例的预期波形

上面的级联示例运行到 `env.now == 6`，`to_vcd(components)` 默认窗口为
cycle 0 至 6，并在 cycle 7 进入终止状态。聚合计数与 outstanding 的逐 cycle
值为：

| 信号 | cycle 0–6 的值 | cycle 7 |
| --- | --- | --- |
| `sender.input` | `1 1 0 0 0 0 0` | 0 |
| `sender.output` | `1 0 0 1 0 0 0` | 0 |
| `delayer.input` | `1 0 0 1 0 0 0` | 0 |
| `delayer.output` | `0 0 1 0 0 1 0` | 0 |
| `delayer.outstanding` | `1 1 0 1 1 0 0` | 0 |
| `expander.input` | `0 0 1 0 0 1 0` | 0 |
| `expander.output` | `0 0 0 1 0 1 1` | 0 |
| `credit_return.input` | `0 0 0 1 0 1 1` | 0 |
| `credit_return.output` | `0 0 0 1 0 1 1` | 0 |
| `credit_pool.input` | `0 0 0 1 0 1 1` | 0 |
| `credit_pool.output` | `1 0 0 1 0 0 0` | 0 |
| `credit_pool.credit` | `0 0 0 0 0 1 2` | 2 |

按组件配对的 10 个 `input.name`、`output.name` 字符串信号在 cycle 0–6
的值如下，`-` 表示该 cycle 没有对应入口或出口记录：

| 信号 | cycle 0–6 的值 | cycle 7 |
| --- | --- | --- |
| `sender.input.name` | `1 2 - - - - -` | `-` |
| `sender.output.name` | `1 - - 2 - - -` | `-` |
| `delayer.input.name` | `1 - - 2 - - -` | `-` |
| `delayer.output.name` | `- - 1 - - 2 -` | `-` |
| `expander.input.name` | `- - 1 - - 2 -` | `-` |
| `expander.output.name` | `- - - 1.11 - 1.12 2.21` | `-` |
| `credit_return.input.name` | `- - - 1.11 - 1.12 2.21` | `-` |
| `credit_return.output.name` | `- - - 1.11 - 1.12 2.21` | `-` |
| `credit_pool.input.name` | `- - - credit.1 - credit.1 credit.1` | `-` |
| `credit_pool.output.name` | `credit.2 - - credit.1 - - -` | `-` |

以上 11 个计数或 outstanding 数字信号在 cycle 7 都为 0，10 个名称信号
都为 `-`；`credit_pool.credit` 在 cycle 7 保持余额 2。一共声明 5 个 scope、
22 个变量：12 个数字 wire（聚合计数、outstanding 或 credit 余额）加 10 个
字符串名称信号；只有 Delayer 有 `outstanding`，只有 CreditPool 有 `credit`。
示例中除 `credit_pool.credit` 外的数字信号最大值都是 1，因此这些 wire 为
1 位宽，`credit_pool.credit` 为 2 位宽；字符串变量声明为
`$var string 1 ...`。`credit_pool.output` 在 cycle 0 的值是 1，表示有一条
输出记录 `Credit(2)`，同一 cycle 的 `credit_pool.output.name` 值是
`credit.2`；cycle 3 该名称信号变为 `credit.1`。credit 余额从初始值 2 在
cycle 0 被扣到 0，cycle 5 回到 1，cycle 6 回到 2。Sender 和 Delayer 的
`output.name` 显示顶层 Packet `1`、`2`，进入 Expander 后被拆成底层 Data，
因此 `expander.output.name` 依次显示 `1.11`、`1.12`、`2.21`。

## 输入校验与测试

除名称、共享 Recorder 和 `end_cycle` 校验外：

- 空的源集合抛 `ValueError`；字符串、数字或不含 `.recorder`/`.name`
  的普通对象抛 `TypeError`。
- 组件携带的 `.recorder` 必须是 `Recorder` 实例，否则抛 `TypeError`。
- `write_vcd` 先完成渲染，再创建父目录并写出；校验失败或渲染失败时不会
  新建父目录或改写目标文件。

定向测试：

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_dataflow_vcd.py -q -W error
```

测试覆盖 scope 与 22 个变量的声明和类型、集成示例的逐 cycle 计数、名称
与 Credit 余额、同 cycle 多条记录的名称逗号连接及重复名称保留、未命名
对象显示 `<unnamed>`、Credit 的 `credit.<amount>` 名称、名称信号无记录及
终止时为 `-`、计数位宽、outstanding 与 credit 延伸到窗口末端及终止保持、
credit 位宽、单个源与注入 Recorder 的组件名、空 Recorder、非法名称/源/
窗口、共享 Recorder（含混合 credit 名称）拒绝，以及 UTF-8、无 BOM、LF 和
父目录创建。
