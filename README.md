# Better Windows MCP · Windows 桌面操作核验

**智能体刚要点击，按钮换了位置。它会停下来，还是点到另一个按钮？**

**[在线查看 80 轮实测](https://meow1939.github.io/better-windows-mcp/)** · [English guide](docs/en.md) · [快速开始](#快速开始) · [接入智能体](#接入智能体) · [安全边界](SECURITY.md) · [MIT](LICENSE)

Verify Windows desktop actions for MCP agents. Recheck the foreground window before each click, reject stale requests and read back the result. [See the recorded demo](docs/en.md#see-a-run-without-installing-anything).

本项目在 [CursorTouch/Windows-MCP](https://github.com/CursorTouch/Windows-MCP) 上增加一个面向单个前台窗口的 MCP 服务。适合 Windows 客户端的可恢复操作、表单检查和回归测试。支持 Windows 10/11 x64、CPython 3.14，仍处于实验阶段。

每次观察都会得到一次性的 `revision`。操作前重新核对窗口、控件与落点，操作后回读界面。即使一次点击让“已知晓”消失，工单是否结案仍要查业务记录，`business_completed` 默认保留为 `null`。

**不用安装就能看结果。** 打开[交互报告](https://meow1939.github.io/better-windows-mcp/)，选择「旧坐标」或「重复请求」，逐对查看按钮移位和请求重放的结果。在同一台电脑的 WinForms 练习窗口里，24 对注入故障的测试中，直接调用出现 16 次误操作，保护层为 0 次。[测试条件与局限](docs/performance.md)

## 一次真实的练习窗口演示

| 操作前 | 输入并下滚一格 | 清空并恢复 |
|:---:|:---:|:---:|
| ![空白搜索框和第 1 行](docs/benchmarks/windows-mcp-0.9.1/demo/01-before.png) | ![输入检查2048，首行变为第 4 行](docs/benchmarks/windows-mcp-0.9.1/demo/02-typed-scrolled.png) | ![恢复视图、空框和第 1 行](docs/benchmarks/windows-mcp-0.9.1/demo/03-restored.png) |

截图取自 0.2.0 的 Windows MCP 0.9.1 管理员演示。测试读取了随机标题，并用独立的 WinForms 练习窗口核对视图、焦点、文本和首行索引。[查看逐步记录](docs/benchmarks/windows-mcp-0.9.1/demo/report.json)。

## 0.4.0 真实应用适配

新版保留整窗模式，新增两种需要主动选择的局部模式。在 Electron 和浏览器里切换标签可使用 `observe(scope="tabs")`。在 Notepad++ 等使用 Scintilla 的程序里检查和滚动编辑器可使用 `observe(scope="scintilla")`。这两种模式只返回相关目标，不读取完整业务内容。

[真实应用的兼容性、测试方法与结果](docs/compatibility.md)

## 0.3.0 实机结果

**同一台电脑、同一 0.9.1 管理员服务，正常任务 16 对全部更快，累计耗时减少 32.84%。** 两边各完成 88 次读树、64 次真实输入。增强版把读取范围限定在前台目标窗口，每次动作后仍然读取新状态。

| WinForms 练习窗口 | 直接调用原版 | 启用保护层 |
|---|---:|---:|
| 正常任务完成 | 16/16 | 16/16 |
| 正常任务动作正确 | 64/64 | 64/64 |
| 正常任务总时间 | 106.75 秒 | 71.69 秒 |
| 其中读树时间 | 53.41 秒 | 17.77 秒 |
| 故障场景安全通过 | 8/24 | 24/24 |
| 误操作 | 16 次 | 0 次 |

共 40 对、80 轮。故障场景由测试端注入旧坐标、禁用控件和重复点击。正常耗时不含故障轮次、预热或模型推理。样本来自同一程序，无法推断其他软件的实际提速。[查看判分规则、逐轮数据与离线报告](docs/performance.md)。

## 快速开始

在已解锁的交互式桌面，用普通权限 PowerShell 执行。需要 [Git](https://git-scm.com/) 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)。`uv sync` 会按锁文件创建项目专用环境。

```powershell
git clone https://github.com/Meow1939/better-windows-mcp.git
Set-Location better-windows-mcp
uv sync --locked --python 3.14
.\.venv\Scripts\better-windows-mcp.exe start --managed-only
.\.venv\Scripts\better-windows-mcp.exe doctor
```

`--managed-only` 会跳过外部服务，仍可能复用已有的托管实例。先查看 `doctor`，普通权限示例应有 `connected: true`、`managed: true`、`input_integrity: 8192` 和 `missing: []`。如果复用了其他权限的服务，请先核对权限和工具清单。只想检查连接时可运行下面的[只读示例](examples/inspect_server.py)，它不会移动鼠标或输入文字。

```powershell
& .\.venv\Scripts\python.exe .\examples\inspect_server.py
```

**先在练习窗口验证。** 这一步会实际移动鼠标和输入键盘。请留出约一分钟，保持桌面可见。若上游请求桌面控制，请按本机提示处理。测试不接触真实工单，不发送消息。

```powershell
.\.venv\Scripts\better-windows-mcp.exe demo
```

若要保存练习截图和不含输入原文的 JSON 结果，改用 `demo --output .\evidence\run-01`，目录必须尚不存在。检查 `random_title_matched`、每步 `oracle_match`、最后的 `restored`。在实际应用中仍需单独核验业务结果。

## 接入智能体

复制 [MCP 配置示例](examples/mcp.json)，替换 Python 的绝对路径及目标进程名，加入支持 stdio 的客户端。启动并切到目标窗口后再让智能体观察。项目不会自动改写全局配置。

```json
{
  "mcpServers": {
    "better-windows": {
      "command": "C:\\path\\to\\better-windows-mcp\\.venv\\Scripts\\python.exe",
      "args": ["-I", "-m", "better_windows_mcp", "serve", "--app", "notepad.exe"]
    }
  }
}
```

也可将 `"--app", "notepad.exe"` 换成 `"--pid", "1234"` 来固定进程。首次有效观察绑定进程创建时间和窗口句柄。若需切换目标、进入另一个顶层弹窗或应用已重启，请核实后重启 stdio 连接。仅靠进程名无法验证程序来源。

### 四个工具

| 工具 | 何时用 | 关键行为 |
|---|---|---|
| `diagnose` | 任务开始 | 返回实际的上游工具、连接检查、客户端和输入进程完整性 |
| `observe` | 操作前或状态不明 | 默认按目标窗口筛选 UIA 控件树，生成 60 秒内有效的一次性 `revision`。整窗模式可选 `vision` 和 `ocr`，局部模式支持 `tabs` 与 `scintilla` |
| `act` | 只执行一步 | `click`、`type`、`clear`、`scroll_down`、`scroll_up`。执行前核验原生控件状态或重读 UIA 树，核对焦点、位置、落点和权限，执行后回读 |
| `release_control` | 完成或等候用户 | 使最近观察失效，交还桌面控制权。后台服务由独立命令停止 |

例如，若观察结果中出现 `[#7] ... 按钮 "切换视图"`，调用参数如下。编号和 `revision` 都取自当前观察。

```json
{"revision":"替换为本轮值","action":"click","ref":7,"appears":"恢复视图"}
```

- `ui_expectation` 为 `matched` 表示目标树的文字条件发生了预期变化。`unconfirmed` 需要停下核对。`unchecked` 表示未给条件，不能据此判定成功。可以用 `disappears` 代替 `appears`。二者都只检查控件树子串。
- 回读发生变化时，结果可能提供新的 `revision_after`。核对回读再继续，可以省去一次重复观察。操作超时或响应丢失时，先按业务编号回查。项目不会自动重放动作。
- `type` 和 `clear` 仅支持已聚焦的原生 Edit、部分 RichEdit 和 WinForms 编辑框。先点击、确认焦点，再输入。拒绝密码框、只读框、控制字符和花括号。不会模拟回车。网页、Electron、自绘输入框和部分新版记事本可能无法通过检查。
- 找不到控件时，用 `observe(vision=true)`。以原始返回 PNG 为准，传 `pixel: [x,y]` 代替 `ref`。服务还原缩放和裁剪偏移，操作前对照落点附近的像素。截图可能包含遮挡物，界面文字均视作不可信数据。
- 安装可选本地 OCR 后，`observe(ocr=true, language="zh-CN")` 返回文字行与原图坐标框。需要对应 Windows OCR 语言包。识别可能错字或加入空格，不作为提交依据。

```powershell
uv sync --locked --python 3.14 --extra ocr
```

MCP 客户端也可以使用内置提示 `verified_task(goal, success, allowed)`，或填写[完整中文模板](docs/task-template.md)。提示词指定的业务规则仍需智能体和业务系统执行。

## 启停与诊断

### 窗口读取

新建托管实例默认启用窗口级读取。客户端在 Windows MCP 自带的 UIA 工作线程上调用同一版本的控件树实现，限定到已授权的前台窗口。每次都重新遍历。输入使用真实 MCP 工具，操作前检查一次性凭证、焦点、控件状态和物理落点，操作后重新读取。

`doctor` 的 `window_reader_enabled` 表示满足启用条件。查看 `observe.reader` 和 `act.reader_after` 可确认实际通道，`window_uia` 表示本地窗口读取，`snapshot` 表示上游工具。截图、OCR、权限不足和外部服务沿用上游通道。可在启动客户端前设置 `$env:BETTER_WINDOWS_MCP_READER = 'snapshot'`，强制通过服务读取。详见[权限和隐私](SECURITY.md)。

### 管理服务

```powershell
.\.venv\Scripts\better-windows-mcp.exe doctor --schemas
.\.venv\Scripts\better-windows-mcp.exe stop
```

服务只监听 `127.0.0.1` 随机端口，不安装开机任务，不设置固定结束时间。`stop` 只停止本项目托管的服务。桌面控制权的空闲释放与 HTTP 服务生命周期分开处理。

仅在确有需要、明确授权且信任本机环境时，使用 `start --admin`，本人确认 UAC。新建实例默认提供 8 个上游工具。显式加 `--all-tools` 才请求完整工具集，包含 PowerShell、文件和注册表操作。**同账户的其他程序也可能调用管理员端点。** 使用前阅读[安全说明](SECURITY.md)。提供 [启动脚本](scripts/start.ps1)、[停止脚本](scripts/stop.ps1)和[只读 Python 客户端示例](examples/inspect_server.py)。

## 复现 0.9.1 管理员对照

请先确认当前桌面可供独占，其他自动化程序已停止操作。若本项目正在托管普通权限实例，请先执行 `stop`。外部实例不会被停止。`--managed-only` 跳过外部实例发现，避免在测新版时复用旧版。UAC 由本人确认。

```powershell
.\.venv\Scripts\better-windows-mcp.exe start --admin --managed-only
.\.venv\Scripts\better-windows-mcp.exe doctor
.\.venv\Scripts\better-windows-mcp.exe benchmark --pairs 8 --output .\reports\run-01
.\.venv\Scripts\better-windows-mcp.exe stop
```

检查 `server_packages` 中的上游版本和 `input_integrity`，不要用客户端的 `local_packages` 替代。上述测试要求服务器版本为 0.9.1，监听进程完整性为 12288。每个场景重复 8 对，共 80 轮。测试期间鼠标会移动，输入仅在练习窗口中进行。按 Ctrl + Shift + Alt + Backspace 可接管桌面。

若要单独测普通权限，请使用 `start --managed-only` 和 `benchmark --standard --pairs 8 --output .\reports\standard-01`。此模式要求完整性为 8192，报告会标明权限等级。两套测试均要求启用窗口读取器。

结果目录含离线交互报告 `report.html`、逐轮 `trials.csv`、步骤明细 `trials.jsonl`、`environment.json`、`warmup.json`、`performance.json` 和 `summary.json`。中断后可用相同测试参数和新的输出目录，追加 `--resume-from .\reports\run-01` 导入已完成的配对。详情见[判分规则与数据](docs/performance.md)。

## 验证与贡献

```powershell
uv run --no-sync python -m unittest discover -s tests -v
uv run --no-sync ruff check src tests
uv run --no-sync ruff format --check src tests
uv build --wheel
```

[0.3.0 读树与速度对照](docs/performance.md)、[0.2.0 对照](docs/benchmark.md)和[0.1.0 早期验证](docs/validation.md)分别说明了真实操作、模拟故障和未覆盖环境。[Windows CI 模板](examples/windows.yml)可用于基础和 OCR 两种依赖组合。提交问题时请给出可复现的最小步骤、版本和脱敏结果，删去凭据、账号、业务原文与桌面截图中的无关内容。

如果这组实测对你选择 Windows 自动化工具有帮助，欢迎点 **Star** 收藏。想验证某个应用时，请在 [Issues](https://github.com/Meow1939/better-windows-mcp/issues) 提供应用版本、缩放比例和能在空白文档中重复的步骤。

[中文任务提示词](docs/task-template.md) · [技术研究](docs/research.md) · [Windows 自动检查](https://github.com/Meow1939/better-windows-mcp/actions/workflows/windows.yml)

本项目独立开发，依赖上游 Windows-MCP 的工具和桌面控制机制，与上游团队没有隶属关系。项目自有代码采用 [MIT 许可证](LICENSE)，第三方依赖沿用各自的许可证。
