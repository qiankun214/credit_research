# DSH Surfer VCD opener

一个本地 DSH 插件：在文档预览中打开 `.vcd` 文件时，用已安装的 [Surfer](https://gitlab.com/surfer-project/surfer) 查看波形；智能体也可以调用 `surfer_open_vcd` 工具。

## 使用

1. 在 DSH 中预览任意本地 `.vcd` 文件，文档标题栏会出现 **在 Surfer 中打开**。
2. 如果启用了 `dsh-better-sidebar`，也可以在它的编辑器标题栏对当前 `.vcd` 点击 **在 Surfer 中打开**，或在文件树中对该文件执行同一操作。
3. 或者对智能体说“用 Surfer 打开 `path/to/waveform.vcd`”，它会调用 `surfer_open_vcd`。

插件使用已安装的 Surfer，不包含也不修改 Surfer。Windows 上会自动查找 `%LOCALAPPDATA%\\Programs\\Surfer\\surfer.exe`，也会查找常见安装目录和 `PATH`。如果 Surfer 安装在别处，可把环境变量 `SURFER_PATH` 指向其可执行文件，或在插件行配置 `surferPath`。

## 边界

- 仅支持本地 `.vcd` 文件，不支持 `.fst`。
- Surfer 是独立桌面进程；关闭面板不会关闭已打开的 Surfer。
- 路径必须是存在的常规文件。错误会显示在按钮旁，并由工具返回。

## 开发与安装

从仓库根目录运行单元测试（使用 DSH 安装内置的 Node 运行时）：

```powershell
$node = 'D:\dsh\resources\runtime\primary-runtime\dependencies\node\bin\node.exe'
& $node --test plugins/dsh-surfer-vcd/test/plugin.test.mjs plugins/dsh-surfer-vcd/test/surfer.test.mjs plugins/dsh-surfer-vcd/test/client.test.mjs
```

此目录已作为本地 bundle 安装。重新安装可在 DSH 的 **插件 → 添加插件** 中选择该目录。更新 Host 代码后，对插件行重新启用即可重新加载；`dsh-better-sidebar` 集成是可选能力，未安装该增强侧栏时仍使用 DSH 自带的文档预览按钮。
