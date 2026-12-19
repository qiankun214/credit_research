# Credit 仿真的 VCD 波形

`credit_sim` 可以把一次已经完成的仿真结果直接写成 VCD 波形。生成器不重新调度，不修改仿真记录，也不根据事件重新计算 Credit 数量。VCD 的头部、时间戳、变化值和收尾都由 PyVCD 写入，业务代码只负责从已有记录构造每个 cycle 的信号值。当前只提供 VCD，不包含 FST 转换或查看器布局文件。

## 使用

```python
from credit_sim import CreditSimulation, SimulationConfig, to_vcd, write_vcd

config = SimulationConfig(
    packet_sizes=(2, 3, 1),
    initial_credits=3,
    link_delay_cycles=2,
    data_service_cycles=2,
    sender_middle_fifo_capacity=-1,
    middle_output_fifo_capacity=2,
)
result = CreditSimulation(config).run()

text = to_vcd(result)                         # UTF-8 文本，LF 换行
path = write_vcd(result, "out/example.vcd")   # 返回实际写出的 Path
```

`write_vcd` 会创建缺失的父目录，以 UTF-8 写出，不添加 BOM，统一使用 LF。两个函数都不修改 `SimulationResult`。

写 VCD 需要依赖 PyVCD（导入名 `vcd`，当前虚拟环境安装的是 `pyvcd==0.5.2`）。重建环境时先安装它；如果当前没有可用的索引或缓存，先为 `uv` 配置可用的包索引或缓存目录。

```powershell
uv pip install --python .\.venv\Scripts\python.exe "pyvcd==0.5.2"
```

仓库提供了一个完整的命令行示例：

```powershell
.\.venv\Scripts\python.exe scripts\export_vcd_demo.py .\out\credit-example.vcd
```

省略输出路径时写到 `out/credit-example.vcd`。示例先运行规格中的 `(2, 3, 1)` Packet 配置，再把这一次运行的结果转换出来。

## 波形纵轴与来源

波形包含五组信号，共 5 个 scope、11 个变量，输出不包含额外的计算量。PyVCD 按 scope 名排序声明，因此 VCD 中从上到下的声明顺序是 `credit`、`credit_return`、`input_packet`、`middle_output_packet`、`output_data`；各 scope 内部的变量按表中顺序声明。查看器显示哪些信号的顺序由查看器决定，生成器不写布局文件。

| scope | 变量 | 位宽 | 来源与行为 |
| --- | --- | --- | --- |
| `credit` | `count` | 需要表示本结果最大 Credit 的最小位数 | 直接等于 `SimulationResult.credit_history[t]`。 |
| `input_packet` | `valid`、`packet_id` | 1 位、Packet 编号宽度 | `sends` 中的 `PacketSendRecord`：在 `send_cycle` 显示一个完整周期的有效脉冲和 `packet_id`。 |
| `middle_output_packet` | `valid`、`packet_id` | 1 位、Packet 编号宽度 | `arrivals` 中的 `PacketArrivalRecord`：在 `arrival_cycle` 显示一个完整周期的有效脉冲和 `packet_id`。 |
| `output_data` | `valid`、`packet_id`、`data_index` | 1 位、Packet 编号宽度、Data 编号宽度 | `data_outputs` 中的 `DataOutputRecord`：在 `[start_cycle, end_cycle)` 整个服务期间 `valid=1`，同时显示 Packet 和 Data 编号。 |
| `credit_return` | `valid`、`packet_id`、`data_index` | 1 位、Packet 编号宽度、Data 编号宽度 | 每条 `DataOutputRecord` 的 `end_cycle` 表示完成和返还：在 `[end_cycle, end_cycle + 1)` 显示该 Data 的身份。 |

所有计数器和编号都是无符号二进制向量。Credit 位宽由本次 `credit_history` 的最大值确定；Packet 编号位宽由三类记录中出现的最大 Packet 编号确定；Data 编号位宽由输出记录的最大 `data_index` 确定。宽度至少为 1 位。无效编号的数值为 0，不写 X；PyVCD 会省略向量值的前导零，读取时按声明的位宽左补零，数值不变。

记录列表中的顺序下标只用于循环，不会成为新的 Packet 或 Data 编号。输出 Data 的身份由 `(packet_id, data_index)` 共同确定。

### 各行为不代表什么

- `input_packet` 只显示 Sender 写下的发送记录。存在输入 FIFO 背压时，Packet 真正进入 FIFO 的时刻可能晚于 `send_cycle`；当前结果没有记录这个入队时刻，波形不把该信号表示成“FIFO 已接收”。
- `middle_output_packet` 显示 Packet 已由中间层交给输出层的时刻，即成功进入输出 FIFO 的到达记录。等待输出 FIFO 空位的阻塞过程不在本信号中单独显示。
- `credit_return` 没有单独的记录列表。规格规定每个 Data 完成时立即返还 1 Credit，现有输出层也在同一 cycle 记录 Data 的 `end_cycle` 后释放 Credit，所以返还时间和身份从完成记录直接投影。不能只看 `credit.count` 是否上升：同一 cycle 如果有发送扣减，余额可能不变或下降。

## 时间轴约定

- 一个整数 tick 是一个抽象 cycle。文件用 `$timescale 1 ns` 提供名义刻度，不表示物理纳秒时间。
- 每个整数 cycle `t = 0 … makespan` 对应半开区间 `[t, t + 1)`。生成器为每个 `t` 赋值，但 PyVCD 只为实际变化的值写赋值行，并在该周期有变化时写 `#t`。某个周期若所有信号都未变化，文件中可以没有该 `#t`；读取时沿用上一次的赋值，结果与逐周期快照相同。`#0` 的初始值用 `$dumpvars` 写出，`#(makespan + 1)` 由关闭写入固定写出。
- 发送、中间层交付、返还 Credit 是瞬时记录，但显示为一个完整周期的有效脉冲，避免在查看器中变成看不见的零宽事件。
- 输出 Data 的 `valid` 是整个服务区间持续的高电平。两个 Data 相邻服务时 `valid` 不会落下，只在边界 cycle 更换 Packet 和 Data 编号。这样连续输出不会被误读成一个长 Data。
- 最后的整数 cycle 是 `makespan - 1`。在 `#(makespan + 1)` 关闭所有 `valid`、将编号归零，并保留最后记录的 Credit 数量。这个终止时间不是新的仿真 cycle，只让最后的返还脉冲拥有完整的显示宽度。

同一 cycle 可以同时有发送、到达、输出服务和返还，各信号分别保持自己的值，不因 Credit 净变化为 0 而互相抵消。

## 用查看器查看 Credit 数量

`credit.count` 是离散的无符号整数，不是自计算的差值。在 GTKWave 中：

1. 打开生成的 `.vcd`，从信号树加入五组所需信号。
2. 右键 `credit.count`，选择 **Data Format → Unsigned Decimal**，避免按二进制显示。
3. 选择 **Analog → Step**，把离散余额画成阶梯线，便于比较各周期的高度。其余 `valid` 和编号保持数字波形即可。

生成器不写 `.gtkw` 布局；这些显示设置属于查看器，不改变 VCD 中的值。

## 规格示例

`SimulationConfig(packet_sizes=(2, 3, 1), initial_credits=3, link_delay_cycles=2, data_service_cycles=2, sender_middle_fifo_capacity=-1, middle_output_fifo_capacity=2)` 的运行结果为 `makespan=16`，记录的 Credit 数量是：

```text
cycle:  0  1  2  3  4  5  6  7  8  9 10 11 12 13 14 15 16
count:  1  1  1  1  2  2  0  0  0  0  0  0  1  1  2  2  3
```

其余四组：

| 信号组 | 有效周期与身份 |
| --- | --- |
| `input_packet` | 0: Packet 0；6: Packet 1；10: Packet 2。 |
| `middle_output_packet` | 2: Packet 0；8: Packet 1；12: Packet 2。 |
| `output_data` | `[2,4)`: (0,0)；`[4,6)`: (0,1)；`[8,10)`: (1,0)；`[10,12)`: (1,1)；`[12,14)`: (1,2)；`[14,16)`: (2,0)。 |
| `credit_return` | 4: (0,0)；6: (0,1)；10: (1,0)；12: (1,1)；14: (1,2)；16: (2,0)。 |

cycle 10 的 Credit 数量与 cycle 9 同为 0，但 `[10,11)` 中同时显示返还 `(1,0)` 和发送 Packet 2。`[16,17)` 显示最后返还 `(2,0)`，`#17` 时所有行为信号关闭，Credit 数量仍为 3。

## 输入要求

输入应是正常的 `CreditSimulation.run()` 结果，其中 `credit_history` 已记录，且长度等于 `makespan + 1`。缺失或长度不符时，`to_vcd` 和 `write_vcd` 会抛出包含 `credit_history` 的 `ValueError`；不提供用事件重算 Credit 的回退路径，写入失败前不会创建目标文件。其余记录一致性沿用有效仿真结果的前提。
