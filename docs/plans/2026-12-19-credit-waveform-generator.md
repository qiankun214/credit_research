# Credit 波形生成器实施计划

> 本文只确定实现方案，不修改仿真代码或安装依赖。评审确认后再按任务实现。

**目标：** 从一次仿真返回的 `SimulationResult` 生成可读的 VCD/FST 波形，在同一个 cycle 刻度下展示 Credit 净变化、输入层发包、中间层交付、输出数据服务和 Credit 返还。

**输入：** 现有 `credit_sim` 的三类记录：`sends`、`arrivals`、`data_outputs`，以及 `initial_credits`、`final_credits`、`makespan`。生成器不重新运行仿真，也不新增逐 cycle 记录。

**架构：** `SimulationResult → WaveTrace → VCD → FST`。`WaveTrace` 是统一、独立于文件格式的周期信号；VCD 由标准库直接写入；FST 由 GTKWave 的 `vcd2fst` 从同一份 VCD 转换。这样两种格式只有一条语义来源。

**技术栈：** 现有 Python 3.12、SimPy 结果对象和 pytest。VCD 写入不需要新 Python 包；FST 需要一个外部可执行文件，见“FST 后端与前置条件”。

## 1. 方案边界

本次做：

- 根据有效仿真结果派生每个周期的信号值，输出 `.vcd`。
- 将同一结果导出为 `.fst`，并检查转换器错误。
- 提供一个直接使用规格示例的导出脚本和信号说明。
- 用独立读取测试验证所有信号的时间位置、编号和宽度。

本次不做：

- 不修改调度、`SimulationResult`、记录器或现有测试。
- 不记录或显示输入 FIFO、输出 FIFO 的实时占用量，也不显示实际阻塞时长。
- 不实现通用 VCD/FST 解析器、波形查看器或自动安装 GTKWave。
- 不为畸形记录补值或做恢复。调用方传入正常仿真产生的结果。

`SimulationResult` 是不变的记录快照。生成器不依赖记录之外的内部状态，因此同一结果重复导出得到相同语义和相同的 VCD 文本。

## 2. 时间约定与信号

### 2.1 cycle 如何变成横坐标

整数 cycle `t` 对应波形中的半开区间 `[t, t + 1)`。记录中发生在 `t` 的瞬时事件用整个 `[t, t + 1)` 的脉冲显示，而不是用零宽度跳变；这样同一周期的事件不会被下一个周期覆盖，也不会在查看器里看不见。

- VCD 使用 `$timescale 1ns` 让查看器有刻度，并注明一个 tick 代表一个抽象 cycle，**不是物理时间**。
- 最终周期是 `makespan - 1`。波形在 `T = makespan + 1` 结束，给最后一个返还事件留下 `[makespan, makespan + 1)` 的可见区间。
- `T` 是终止边界，不是额外的一轮仿真。在 `T` 关闭所有脉冲、把编号总线归零；Credit 的最终余额保留。
- 常规信号只在发生变化的时间点赋值，查看器在整个区间保持该值。`credit.change` 和 `credit.balance` 则每个 `t = 0 … makespan` 都写一次，包括值为 0 的周期，便于直接读出每个 cycle 的变化量。

一个周期可以同时有多个行为。脉冲之间不互相排斥，净变化也不代替事件：例如返还 `+1` 与发送消耗 `-1` 同拍发生时，`credit.change` 为 0，但 `credit_return.valid` 和 `input_packet.valid` 都应为 1。

### 2.2 输出信号

VCD 层级使用表中的 scope 和信号名，例如 `credit.change`。共有 5 个 scope、12 个信号。

| 范围 | 信号 | 类型 | 含义 |
| --- | --- | --- | --- |
| `credit` | `change` | 有符号总线 | 本 cycle 净变化：返还总数减去发送扣除总数。每个 cycle 都赋值。 |
| `credit` | `balance` | 有符号总线 | 本 cycle 末的 Credit 余额。每个 cycle 都赋值；它是根据记录重建的校验量。 |
| `credit_return` | `valid` | 1 位 | 有 Data 在本 cycle 完成并返还 Credit 时，在 `[end_cycle, end_cycle + 1)` 为高。 |
| `credit_return` | `packet_id` | 无符号总线 | 完成返还的 Data 所属 Packet；无效时为 0。 |
| `credit_return` | `data_index` | 无符号总线 | 完成返还的 Data 编号；无效时为 0。 |
| `input_packet` | `valid` | 1 位 | 输入层在 `[send_cycle, send_cycle + 1)` 提交了一个 Packet。 |
| `input_packet` | `packet_id` | 无符号总线 | 被提交的 Packet 编号；无效时为 0。 |
| `middle_output_packet` | `valid` | 1 位 | 中间层在 `[arrival_cycle, arrival_cycle + 1)` 交付了一个 Packet。 |
| `middle_output_packet` | `packet_id` | 无符号总线 | 被交付的 Packet 编号；无效时为 0。 |
| `output_data` | `valid` | 1 位 | 输出层在 `[start_cycle, end_cycle)` 服务该 Data，整个服务期间保持为高。 |
| `output_data` | `packet_id` | 无符号总线 | 当前服务的 Packet 编号；无效时为 0。 |
| `output_data` | `data_index` | 无符号总线 | 当前服务的是该 Packet 的第几个 Data；无效时为 0。 |

编号使用记录中的原始值，不重新编号。Data 的完整身份是 `(packet_id, data_index)`，因为记录中没有单独的全局 Data 编号。Packet 编号宽度取最大编号所需位数，Data 编号宽度取最大 `data_index` 所需位数，至少 1 位；不固定为 1 位或 32 位。编号为 0 时仍保留至少 1 位。

Credit 两个信号按二进制补码写入有符号总线，宽度覆盖结果中可能出现的值和符号，至少 2 位，不假设一个固定的 32 位上限。查看器若按无符号显示，可切换为有符号；文档会给出这一说明。

### 2.3 每个波形来自哪条记录

- **输入 Packet：** 一条 `PacketSendRecord(p, t)` 产生 `input_packet.valid=1, packet_id=p`，区间为 `[t, t+1)`。它表示 Sender 已扣 Credit 并发出记录。`Cin` 背压时，记录中的 `send_cycle` 可能早于 Packet 真正进入输入 FIFO 的时间；后者没有被记录，因此不把该信号标为“FIFO 接收”。
- **中间层输出：** 一条 `PacketArrivalRecord(p, t)` 产生 `middle_output_packet.valid=1, packet_id=p`，区间为 `[t, t+1)`。按现有实现，它表示 Packet 已在 `t` 成功进入输出 FIFO，等待输出的时间已包含在 `arrival_cycle` 中。
- **输出 Data：** 一条 `DataOutputRecord(p, d, a, b)` 在整个 `[a, b)` 内保持 `output_data.valid=1`，并显示 `packet_id=p, data_index=d`。连续的两个 Data 可以不产生低电平间隙：`valid` 保持为高，只在下一边界更换 ID。这样既能看出服务的持续时间，也能在背靠背发送时分辨每个 Data。
- **返还 Credit：** `DataOutputRecord` 在 `b=end_cycle` 完成时，现有模型立即返还 1 Credit。生成器从这条记录得到 `credit_return.valid=1` 和对应身份，区间为 `[b, b+1)`。现有输出串行且每个 Data 至少占一个 cycle，所以同一 cycle 最多完成一个 Data；返还信号不需要按累计数编码。
- **Credit 变化与余额：** 不依赖 viewer 对 Credit 信号做运算，由生成器按 2.4 的公式算出后分别赋值。

### 2.4 派生规则

先求出每个 Packet 的 Credit 大小；大小等于该 Packet 的 Data 数，不另外假设输入配置的布局：

```text
size[p] = count(data_outputs where packet_id == p)

returns(t) = count(data_outputs where end_cycle == t)
spent(t)   = sum(size[p] for sends where send_cycle == t and packet_id == p)
change(t)  = returns(t) - spent(t)
balance(t) = initial_credits + sum(change(k) for k in 0..t)
```

`balance(makespan)` 应与 `final_credits` 相等，这是测试对派生结果的独立检查。生成器不在运行时重新调度，也不以 `final_credits` 反推中途值。`credit_return`、`credit.change` 来自完成记录和发送记录，与模拟器中 `release(1)`、扣除 Credit 的位置对应。

### 2.5 规格示例的预期波形

使用现有规格的计算示例：Packet 大小为 `(2, 3, 1)`，初始 Credit 为 3，链路延迟为 2 个 cycle，每个 Data 服务 2 个 cycle，输入 FIFO 不限制，输出 FIFO 容量为 2。它给出 `makespan=16`。

| cycle | `credit.change` | 周期末 `credit.balance` | 同周期其他行为 |
| --- | --- | --- | --- |
| 0 | -2 | 1 | 输入 Packet 0 |
| 1–3 | 0 | 1 | `[2,3)`：中间层交付 0，同时输出 Data 0 开始 |
| 4 | +1 | 2 | 返还 `(0,0)`；输出继续服务 `(0,1)`，`valid` 不落下 |
| 5 | 0 | 2 | — |
| 6 | -2 | 0 | 返还 `(0,1)`，输入 Packet 1；两个行为同拍 |
| 7–9 | 0 | 0 | — |
| 10 | 0 | 0 | 返还 `(1,0)`，输入 Packet 2；净变化为零，但两个脉冲都应为高 |
| 11 | 0 | 0 | — |
| 12 | +1 | 1 | 返还 `(1,1)` |
| 13 | 0 | 1 | — |
| 14 | +1 | 2 | 返还 `(1,2)` |
| 15 | 0 | 2 | — |
| 16 | +1 | 3 | 返还 `(2,0)`，显示在 `[16,17)`；17 为终止边界 |

该例同时覆盖负数、净零的同拍事件、背靠背 Data 和末尾返还，作为第一项验收样本。

## 3. 代码结构

| 文件 | 动作 | 责任 |
| --- | --- | --- |
| `credit_sim/waveform.py` | 新增 | `WaveTrace` 的内部表示、从结果派生周期信号、写出 VCD。不依赖 FST 工具。 |
| `credit_sim/fst.py` | 新增 | 定位并调用 `vcd2fst`，管理临时 VCD，生成本次请求的 FST。 |
| `credit_sim/__init__.py` | 修改 | 导出 `write_vcd`、`write_fst`，调用方不必知道内部模块划分。 |
| `scripts/export_waveform_demo.py` | 新增 | 用 2.5 的规格示例运行仿真并导出文件，便于查看实际产物。 |
| `tests/test_waveform.py` | 新增 | 派生值、VCD 内容和读回语义的测试。 |
| `tests/test_fst_export.py` | 新增 | 转换器缺失/失败的处理，以及真实转换器存在时的 FST 读回测试。 |
| `docs/waveform.md` | 新增 | 信号表、时间约定、调用方法、查看器显示说明与 FST 前置条件。 |
| `README.md` | 修改 | 只增加波形功能的入口和文档链接；没有 README 时不为此项另建项目介绍。 |

内部 `WaveTrace` 保存每个信号的声明信息和变化点，不保存 VCD 字符串。VCD 写入器只负责把 `WaveTrace` 序列化；FST 适配器只负责转换文件。这样以后增加查看器布局时不需要改变派生逻辑。

对外接口保持两个明确的动作：

```python
write_vcd(result: SimulationResult, path: str | Path) -> Path
write_fst(
    result: SimulationResult,
    path: str | Path,
    *,
    vcd2fst: str | Path | None = None,
) -> Path
```

两者均返回写出的目标路径。扩展名不参与格式推断；FST 工具路径只对 `write_fst` 有影响，缺少它不影响 `write_vcd`。

## 4. 分步实施

### 任务 1：建立唯一的周期信号表示

1. 在 `tests/test_waveform.py` 固定 2.5 的期望：每个 cycle 的净变化和余额、各类事件的起止区间、同拍行为和末尾返还；另加一个编号超过一位的案例。此时实现尚未存在，测试应失败。
2. 在 `credit_sim/waveform.py` 定义内部 `WaveTrace` 和派生函数。按 `data_outputs` 统计 Packet 大小，按 `sends`、`arrivals`、`data_outputs` 生成事件区间，按公式生成逐 cycle Credit 值；对每个 cycle 给出该时刻生效的全部信号。
3. 检查连续输出不需要额外的内部事件：下一条 Data 的起始边界同时结束上一条的服务状态并更改两个编号，普通状态保持即可。

测试覆盖：规格示例的全部 cycle；同拍发生返还和发送、但净变化为零的 cycle；返还与下一条 Data 开始同拍；不同 Packet 的 `(packet_id, data_index)` 都正确；负变化和正变化；末周期返还持续到终止边界。

### 任务 2：原生写出 VCD 并读回验证

1. 在同一个测试文件加入仅用于测试的轻量 VCD 文本读取器，把信号变化按时间采样回快照，用于和 `WaveTrace` 逐项比较。它不是将要交付的解析功能。
2. 实现 VCD 头部：名义 timescale、固定顺序的 5 个 scope、各信号的名称/类型/宽度，以及“一个 tick 是一个 cycle、Credit 为补码”的注释。使用稳定标识，不输出随当前时间变化的内容，使同一结果生成相同文本。
3. 在 `#0` 初始化全部信号。对每个 cycle，写出该刻发生变化的状态以及 `credit.change`、`credit.balance`；在 `T=makespan+1` 关闭有效信号、归零编号，保留最终余额。遵循 VCD 的向量位数规则，负数写为定宽补码。
4. 先跑新增测试，再跑原有 `tests/test_credit_simulation.py`。生成器只读取结果，原有行为应完全不变。

测试覆盖：读回后的每个 cycle 值与原信号一致；0 值仍有赋值且宽度正确；单周期和跨周期 `valid` 的长度正确；背靠背 Data 边界上的编号更换正确；末尾返还和终止归零正确；报文、数据编号较大时宽度足够；负数读回仍为负数。测试辅助代码只解释生成器实际使用的 VCD 形式，不尝试兼容任意外部 VCD。

### 任务 3：接入 FST 转换器

**先做工具预检。** 需要 GTKWave 提供的 `vcd2fst`（Windows 通常为 `vcd2fst.exe`），验证阶段另需同包 `fst2vcd`。若尚未安装，先请用户提供 GTKWave 路径或由用户安装；实施者不自行下载二进制。缺少工具时只交付已经验证的 VCD，不把 FST 标为完成。

1. 在 `credit_sim/fst.py` 依次从显式参数、环境变量 `VCD2FST`、`PATH` 查找转换器。显式路径优先；不猜测编辑器的安装目录。
2. `write_fst` 把同一结果的 VCD 写到独立的临时目录，用参数列表调用 `vcd2fst <临时.vcd> <临时.fst>`，不经过 shell。成功后将 FST 放到目标路径，并清理临时文件。
3. 找不到工具、进程无法启动、非零退出或未生成结果时，给出包含具体原因和 stderr 摘要的错误；目标位置不留下半成品。错误不触发自动安装或替代的 FST 编码器。
4. 用真实工具生成 FST，再调用 `fst2vcd`，用任务 2 的采样方法核对信号层级和每个 cycle 的 12 个信号。FST 可以不保留“值未变化”的重复赋值，因此比较的是每个时间点的有效值，不是两个 VCD 文件逐行相等。另用受控的失败进程检查错误路径；这种替身只测试进程处理，不用于证明 FST 正确性。

### 任务 4：示例脚本与文档

1. 在 `credit_sim/__init__.py` 导出两个函数。
2. 添加演示脚本，使用 2.5 的配置，接受格式（`vcd` / `fst`）和输出路径，运行现有仿真并调用对应接口。这样“从记录到波形”的入口可以直接复现，不另带一份手工示例数据。
3. 在 `docs/waveform.md` 写明信号、区间约定、Credit 补码显示、输入信号只代表发送记录、FST 工具位置与失败行为。README 只有已存在时才补链接。
4. 重新运行全部测试，并用示例分别生成 VCD 和 FST。若有 GTKWave 图形查看器，再打开产物确认信号可添加、末周期返还可见；这一步是展示检查，不取代自动化读回。

## 5. 验证命令与完成标准

从项目根目录使用现有虚拟环境；不安装新的 Python 依赖。

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_waveform.py -q
.\.venv\Scripts\python.exe -m pytest tests\test_fst_export.py -q
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts\export_waveform_demo.py vcd .\out\credit-example.vcd
.\.venv\Scripts\python.exe scripts\export_waveform_demo.py fst .\out\credit-example.fst
```

最后一条需要已配置可用的 `vcd2fst`。命令以实际实现时脚本的参数约定为准，行为不依赖 shell 重定向或管道。

完成必须同时满足：

- 一条 `SimulationResult` 可分别导出 VCD/FST；五种要求各有明确信号，Packet 行为带编号，输出 Data 带 Packet 编号和 Data 编号，返还行为可辨认。
- 每个整数 cycle 都有 `credit.change` 和余额；规格示例的总账与 2.5 一致，派生余额最终等于 `final_credits`。
- 同拍返还与发送不因净变化为零而丢失；跨多个 cycle 的输出和末尾返还都完整可见；超出一位宽度的编号能正确读回。
- VCD 不依赖新 Python 包。FST 使用真实 GTKWave 工具成功写入并读回；只有模拟转换器的结果不足以通过验收。
- 原有仿真测试继续通过，调度、记录和结果类型没有改动。

## 6. 评审时需确认的两点

1. **FST 工具来源：** 当前环境没有 `vcd2fst`/`fst2vcd`。可提供已有 GTKWave 目录，或确认先实现并验证 VCD、等工具可用后再完成 FST 验收。若要求安装时完全不需要外部工具，需要另行确定转换器分发方式；原生手写 FST 和当前仅支持 Linux wheel 的 `pylibfst` 不在本方案内。
2. **波形语义：** 采用“一个 cycle 一个区间、事件占一周期、输出 Data 覆盖服务区间、余额取周期末值”，并且 `input_packet` 表示 Sender 的发送记录而非 FIFO 实际入队时刻。若希望看到实际入队等待或队列占用，需要先扩展仿真记录，不属于本生成器能从现有结果推导的内容。
