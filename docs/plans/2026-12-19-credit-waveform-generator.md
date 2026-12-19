# Credit VCD 波形生成器实施计划（第一步：仅 VCD）

> 本文只确定实施方式，不修改代码。本版取代 2026-12-19 的上一版方案；执行时使用 executing-plans，按任务逐项实现和验证。

> 后续变更（2026-12-19）：用户要求改用 PyVCD；当前实现由 PyVCD 写出 VCD，依赖和实际输出约定以 `docs/vcd.md` 为准。下文保留原方案作为历史记录，其中“只用标准库”和“每个周期完整写一次”的要求已被替代。

**Goal:** 直接从一次仿真已经保存的结果生成一个 VCD 文件，在相同的 cycle 刻度下显示 Credit 数量、输入层发出的 Packet、中间层输出的 Packet、输出层服务的 Data，以及输出层返还 Credit 的行为。

**Architecture:** `SimulationResult（已有记录） → 每周期状态 → VCD 文本`。不重新仿真，不根据事件重算 Credit 数量；只在内存中按记录填写每个周期的波形状态，再用 Python 标准库写成 VCD。第一步不包含 FST。

**Tech Stack:** 现有 Python 3.12、`SimulationResult`、pytest；只用标准库写文件。不增加 Python 包，不调用外部程序。

## 1. 先按当前代码核实数据来源

生成器的输入是现有 `CreditSimulation(...).run()` 返回的 `SimulationResult`。`SimulationRecorder` 保存发送、到达、Data 输出三个列表；Credit 数量由 `CreditPool` 逐周期记录，最终也一起放进同一个结果。因此生成器不需要访问私有的 Recorder 对象。

| 需要显示的纵轴 | 当前已有的记录 | 直接转换方式 |
| --- | --- | --- |
| Credit 数量 | `SimulationResult.credit_history[t]`，即 cycle `t` 结束后的可用 Credit | 每个整数 cycle 直接取该值作为 `credit.count`，不计算差值，不从发送和完成记录推导余额。 |
| 输入层发出 Packet | `sends` 中的 `PacketSendRecord(packet_id, send_cycle)` | `send_cycle` 写一个周期宽的 `valid=1` 脉冲，编号直接取 `packet_id`。 |
| 中间层输出 Packet | `arrivals` 中的 `PacketArrivalRecord(packet_id, arrival_cycle)` | `arrival_cycle` 写一个周期宽的 `valid=1` 脉冲，编号直接取 `packet_id`。该记录在 Packet 成功进入输出 FIFO 时写入。 |
| 输出层输出 Data | `data_outputs` 中的 `DataOutputRecord(packet_id, data_index, start_cycle, end_cycle)` | 在记录的 `[start_cycle, end_cycle)` 内保持 `valid=1`，同时显示记录中的 Packet 编号和 Data 编号。 |
| 输出层返还 Credit | 没有单独的“返还记录”列表；`data_outputs` 的每条 `DataOutputRecord` 有一个 `end_cycle` | 每个 `end_cycle` 写一个周期宽的 `valid=1` 脉冲，并从同一记录取 Packet、Data 编号。 |

两点必须说清楚，避免生成器做了记录之外的事：

- **Credit 数量是记录值，不是生成器算出来的值。** 现有测试已经确认正常结果满足 `len(credit_history) == makespan + 1`。生成器按下标复制，不重新执行 `returns - spent`，也不生成“变化量”或重建余额。
- **Credit 返还没有单独一行记录，但完成记录已足以唯一确定它。** 现有规格规定每个 Data 完成时恰好立即返还 1 个 Credit，输出层实现也是先记录 Data 的结束 cycle，再在同一 cycle 释放 Credit。因此返还脉冲只从 `data_outputs` 的结束 cycle 和身份字段投影，不从 `credit_history` 是否上涨猜测：返还和发送发生在同一 cycle 时，净余额可以不变，例如示例的 cycle 10。本步不为返还新增 Recorder 字段。

术语按当前三层实现对齐：Sender 是首层，所以上表的“输入层发出 Packet”指 Sender 发出的 `sends` 记录；`arrivals` 是中间层交给输出层的记录。输出层自身发的是 Data，不另发一个 Packet。若“输出 layer 输出 Packet”指的不是 Sender 的这一组记录，需要先指出缺少的记录；不能从现有结果生成第四个事件列表。

## 2. 第一步的范围

做：

- 从有效的 `SimulationResult` 直接生成 VCD 字符串和 `.vcd` 文件。
- 显示上表的五组信息；Packet 行为带 Packet 编号，Data 行为带 Packet/Data 编号。
- 用一个真实仿真结果演示导出，写清如何用查看器查看。
- 用不依赖生成器内部实现的 VCD 读取测试核对每个周期。

暂不做：

- 不做 FST，不查找、安装或调用 `vcd2fst`。以后如需 FST，再以已经生成的 VCD 为输入另写一步。
- 不修改 `CreditPool`、各层、`SimulationRecorder`、`SimulationResult` 或现有记录语义；不增加 Credit 差额、队列占用、阻塞时长等新信号。
- 不生成 GTKWave 保存布局或图形界面。查看器里把数字总线显示为阶梯/模拟量是查看设置，不改变 VCD 内容。
- 不修复畸形结果，不提供“没有 `credit_history` 时重算”的备用路径。

`credit_history` 在 `SimulationResult` 中有默认空元组，只是为旧的构造调用保留兼容。新的导出接口要求它已记录且长度为 `makespan + 1`；缺失或长度不符时抛出带字段名的 `ValueError`，不写没有 Credit 纵轴的 VCD，也不猜测余额。其余一致性属于有效仿真结果的前提。

## 3. 周期、纵轴和 VCD 表示

### 3.1 时间轴

- 一个整数 tick 就是一个抽象 cycle；`$timescale 1ns` 只是让查看器有名义刻度，不代表物理纳秒时间。
- cycle `t` 显示在区间 `[t, t+1)`。在 `#t` 发出该周期的状态，状态一直保持到下一个时间点。
- 瞬时行为（发送、中间层交付、Data 完成返还）用整个周期的 `valid=1` 显示，避免看不见的零宽事件。
- 输出 Data 不是单周期脉冲：`valid` 在记录的服务区间内持续为 1。两个 Data 背靠背时 `valid` 可以一直为高，但在边界周期同时更换 Packet/Data 编号。
- 最后一个周期是 `makespan - 1`。在 `T = makespan + 1` 关闭所有脉冲、编号归零，并让 Credit 数量保持最后一个已记录值。这样最后完成的 Data 在 `makespan` 的返还脉冲有完整的 `[makespan, makespan + 1)` 可见区间；`T` 只是文件收尾时间，不是新 cycle。

### 3.2 VCD 中的纵轴

从上到下按五组声明，共 5 个 scope、11 个变量：

| scope | 变量 | VCD 类型 | 每个周期的值 |
| --- | --- | --- | --- |
| `credit` | `count` | 无符号向量 | 直接等于 `credit_history[t]`；每个 `t = 0 … makespan` 都写出。 |
| `input_packet` | `valid`、`packet_id` | 1 位线、无符号向量 | 有 `send_cycle == t` 的记录时为 1 和该 Packet 编号，否则为 0。 |
| `middle_output_packet` | `valid`、`packet_id` | 1 位线、无符号向量 | 有 `arrival_cycle == t` 的记录时为 1 和该 Packet 编号，否则为 0。 |
| `output_data` | `valid`、`packet_id`、`data_index` | 1 位线、两个无符号向量 | 在 `start_cycle <= t < end_cycle` 时为 1 和该 Data 的二元身份，否则为 0。 |
| `credit_return` | `valid`、`packet_id`、`data_index` | 1 位线、两个无符号向量 | 有 `end_cycle == t` 的完成记录时为 1 和该 Data 的二元身份，否则为 0。 |

不再有 `credit.change`、`credit.balance` 等生成器自算量。`credit.count` 使用无符号二进制向量而不是有符号整数。编号也是无符号二进制向量；Packet 编号与 Data 编号是两个独立字段。日志顺序中的下标不是新编号。

位宽按本次结果实际需要的最大值计算，至少 1 位：`width = max(1, max_value.bit_length())`。Credit 的最大值取 `credit_history` 中的最大值；Packet 总线的最大值取 `sends`、`arrivals`、`data_outputs` 出现的 Packet 编号最大值；Data 总线取 `data_outputs` 中最大的 `data_index`。例如 Credit 达到 3 需要 2 位，Packet `2` 需要 2 位；所有值都为 0 时仍保留 1 位。无效时编号写同宽的 0，不留空或 X。

`credit_history` 是离散计数值。为了能纵向比较，文档说明在 GTKWave 中给 `credit.count` 选择 Analog → Step，并把数据格式设为 Unsigned Decimal；生成器不内嵌查看器配置。VCD 本身保存准确的数值随时间变化。

### 3.3 写出方式

每个 `t = 0 … makespan` 写一个 `#t`，随后写该时刻全部 11 个变量的状态；在 `#T` 写关闭状态：`valid` 为 0、编号为 0、`credit.count` 保持最后记录值。每个周期都完整写一次，含未变化的值和值为 0 的周期。这样文件本身就是逐 cycle 的状态表，不要求读取方根据跳变推断缺省状态；重复赋值是合法 VCD。

固定写入顺序和稳定的标识码。头部只有版本、名义 timescale、scope/变量声明和 `$enddefinitions`；不写当前日期、绝对路径等每次变化的内容。编号和值的转换如下：

```text
时间：  #t
状态：  $dumpvars ... $end（只在 #0）
向量：  b<恰好 width 位的无符号二进制> <标识码>，例如 b10 ! => #3
单线：  0<标识码> 或 1<标识码>
```

`to_vcd` 返回使用 LF 的 UTF-8 字符串；`write_vcd` 自动建立父目录，以 UTF-8、LF 写出并返回实际 `Path`，风格与现有 `save_json` 一致。先在内存生成完整文本再写文件。

## 4. 规格示例作为第一组验收数据

使用现有规格示例：`SimulationConfig((2, 3, 1), 3, 2, 2, sender_middle_fifo_capacity=-1, middle_output_fifo_capacity=2)`，运行后 `makespan=16`。直接取到的 `credit_history` 是：

```text
cycle:    0  1  2  3  4  5  6  7  8  9 10 11 12 13 14 15 16
count:    1  1  1  1  2  2  0  0  0  0  0  0  1  1  2  2  3
```

其余四组在 VCD 中的完整预期：

| 纵轴 | 应出现的周期、编号 |
| --- | --- |
| `input_packet` | t=0 → P0；t=6 → P1；t=10 → P2。其余周期 0。 |
| `middle_output_packet` | t=2 → P0；t=8 → P1；t=12 → P2。其余周期 0。 |
| `output_data` | `[2,4)` → (P0,D0)；`[4,6)` → (P0,D1)；`[8,10)` → (P1,D0)；`[10,12)` → (P1,D1)；`[12,14)` → (P1,D2)；`[14,16)` → (P2,D0)。其余周期 0。 |
| `credit_return` | t=4 → (P0,D0)；t=6 → (P0,D1)；t=10 → (P1,D0)；t=12 → (P1,D1)；t=14 → (P1,D2)；t=16 → (P2,D0)。其余周期 0。 |

这个例子同时检查：

- cycle 10 的 `credit.count` 与上一周期同为 0，但返还 `(P1,D0)` 和发送 P2 的脉冲都必须存在，说明返还来自完成记录而不是余额上涨。
- `[2,4)` 与 `[4,6)`、`[8,10)` 与 `[10,12)` 等相邻 Data 期间 `output_data.valid` 连续为高，但边界周期编号改变，不能漏掉其中一个 Data。
- t=16 的最后返还显示在 `[16,17)`；`#17` 是收尾边界，`credit.count` 仍为 3，其余全部关闭。

## 5. 代码改动位置

| 文件 | 动作 | 内容 |
| --- | --- | --- |
| `credit_sim/vcd.py` | 新增 | 输入校验、记录到周期状态的投影、VCD 文本渲染、文件写入。 |
| `credit_sim/__init__.py` | 修改 | 导出 `to_vcd`、`write_vcd`。 |
| `scripts/export_vcd_demo.py` | 新增 | 运行第 4 节的规格示例并写出 VCD，便于直接打开查看。 |
| `tests/test_vcd.py` | 新增 | 用测试专用读取器核对 VCD 的声明、位宽和周期状态。 |
| `docs/vcd.md` | 新增 | 五组波形、来源记录、时间约定、调用方式、查看器显示设置。 |

没有要求改动的现有模块：`credit.py`、`sender.py`、`middle.py`、`output.py`、`simulation.py`、`entities.py` 均不改。对外接口只有两个：

```python
to_vcd(result: SimulationResult) -> str
write_vcd(result: SimulationResult, path: str | Path) -> Path
```

`write_vcd` 先调用 `to_vcd`，再创建父目录并写文件。暂不引入公共 `WaveTrace` 类或通用 VCD 模型；当前只有一种输出格式和一个数据源，内部用周期状态字典或小型私有数据类即可，避免提前为 FST 设计抽象。

## 6. 分步任务

### Task 1：用测试固定“记录到周期状态”的结果

**Files:** Create `tests/test_vcd.py`、`credit_sim/vcd.py`。

1. 在测试文件中写一个只服务于本测试的轻量读取器。读取 `$scope`、`$var`、`$enddefinitions`、时间戳和值变化，按标识码保存当前值；它能读出每个信号的声明位宽和任意整数时间的有效值。只支持本生成器使用的标量/二进制向量写法，不把它做成产品级 VCD 解析器。
2. 用 `CreditSimulation` 运行第 4 节配置，断言 `credit_history` 的 17 个值。再断言测试读取器读回 `to_vcd(result)` 后：t=0…16 的 `credit.count` 逐项等于原 `result.credit_history`；四个事件组在表中列出的周期、编号完全一致，其余周期为 0。
3. 单独断言 t=10 的 Credit 数量没有变化但两个行为仍为高，以及背靠背 Data 的连续 `valid` 和边界编号。另在 t=17 断言所有 `valid` 和编号为 0、Credit 仍为最终记录值。
4. 运行 `.\.venv\Scripts\python.exe -m pytest tests\test_vcd.py -q`。此时导入失败是预期的失败原因。

写文件测试通过本文件的 fixture 在仓库内用默认权限创建唯一目录，并在结束后删除。这是当前 Windows 沙箱的验证结果：pytest 默认临时目录以私有权限创建后会立即无法读取或清理；改用自定义目录，不改动现有仿真测试。

### Task 2：实现直接投影和最小 VCD 写出

**Files:** Modify `credit_sim/vcd.py`。

1. 实现输入检查：`credit_history` 必须非空且长度等于 `makespan + 1`，否则在生成文本前抛 `ValueError`。不在这里重算或修复 Credit 数量，也不复制完整调度不变量检查。
2. 从四个已有来源构造每个 `t=0…makespan` 的状态。`credit.count` 只读 `credit_history[t]`；发送和到达记录只读各自 cycle 字段并映射为单周期有效；Data 在记录的整数区间内有效；返还只从每个完成记录的 `end_cycle` 映射为单周期有效。无效时编号取 0。对于正常结果，同一 cycle 的发送、到达、完成各自最多一条，沿用模型约束。
3. 根据第 3.2 节算位宽，并只在 `#T` 做一次关闭。写固定顺序的 scope/变量、标量及定宽二进制向量。不要把 `credit.count` 当有符号数，也不要写事件之间的非整数时间点。
4. 重跑 Task 1 的命令，预期全部通过。

### Task 3：补齐位宽、输入和文件边界

**Files:** Modify `credit_sim/vcd.py`、`tests/test_vcd.py`。

1. 增加测试：最大 Credit 为 0、最大编号为 0 时变量仍至少有 1 位；具有多位编号和多位 Credit 的结果按实际所需宽度声明并正确读回。至少覆盖示例中 Packet 2、Data 2 已需要 2 位的情况，不只验证编号 0/1。
2. 增加对空 `credit_history` 和长度不等于 `makespan+1` 的 `SimulationResult` 的测试，断言 `ValueError` 包含 `credit_history`，并且不会生成一个用事件重算的替代余额表。
3. 验证同一结果连续调用 `to_vcd` 文本相同；`write_vcd` 返回 `Path`、自动创建缺失父目录、内容与 `to_vcd` 相同并使用 LF。另验证只读调用不修改 `SimulationResult` 的元组字段，导出不重新运行仿真。
4. 运行新增测试和原有全套测试。新增测试必须全部通过；现有仿真测试的通过情况单独记录，不能把环境导致的 setup error 算成实现失败或成功。

### Task 4：接入公共入口、示例和查看说明

**Files:** Modify `credit_sim/__init__.py`；Create `scripts/export_vcd_demo.py`、`docs/vcd.md`。

1. 从 `credit_sim/__init__.py` 导出 `to_vcd` 和 `write_vcd`，把两者加入 `__all__`。
2. 添加示例脚本：构造第 4 节的 `SimulationConfig`，运行 `CreditSimulation(...).run()`，调用 `write_vcd(result, output_path)` 并打印实际路径。脚本是薄入口，不复制或手写记录。
3. 在文档中列出五组信号与来源、t/[t,t+1)/T 的含义、Credit 为无符号阶梯数值、输入/中间层 Packet 仅表示 Sender 发送和中间层成功交付、返还来自 Data 完成记录，以及 FST 尚不在本步范围。说明如何调用两个函数和运行示例。
4. 运行第 7 节命令，打开生成的 VCD 检查信号层级和数值；有 GTKWave 时可按文档把 `credit.count` 显示为阶梯模拟量。自动验收不依赖图形查看器。

## 7. 验证命令和完成标准

在项目根目录执行；不需要安装依赖或 FST 工具。

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_vcd.py -q
.\.venv\Scripts\python.exe scripts\export_vcd_demo.py .\out\credit-example.vcd
.\.venv\Scripts\python.exe -m pytest -q
```

第一步完成必须满足：

- 输入只是一次仿真返回的 `SimulationResult`；不重新仿真，不访问私有 Recorder，不增加仿真记录。
- Credit 的数量逐周期与 `credit_history` 相同；行为波形只来自已有 `sends`、`arrivals`、`data_outputs` 及完成记录对应的返还投影。
- 五组波形齐全：Credit 数量、输入层 Packet 行为、中间层 Packet 行为、输出 Data 行为并带 Packet/Data 编号、返还 Credit 行为。VCD 读回检查规格示例的全部周期和末尾关闭状态。
- 同一 cycle 的返还与发送都能看到，背靠背 Data 不丢失；不同编号位宽和 0 值不会生成错误位串。
- 输出为可被查看器打开的 VCD 文本，不依赖新包或外部转换器。FST 与第二阶段的方案另行评审，本文不将其列为本次完成项。

实现前唯一需要确认的术语是第 1 节的首个 Packet 纵轴：本计划将它对应到 Sender 发出 `sends` 的记录。如果另有所指，当前 Recorder 没有那类记录，应先修正需求或记录范围，而不是在生成器里补造波形。
