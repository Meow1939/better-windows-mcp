# 更好的 Windows MCP

**让智能体在操作 Windows 桌面之后，能说明界面到底发生了什么。**

[快速开始](#快速开始) · [接入智能体](#接入智能体) · [中文任务提示词](docs/task-template.md) · [实测记录](docs/validation.md) · [技术研究](docs/research.md) · [安全边界](SECURITY.md)

本项目在 [CursorTouch/Windows-MCP](https://github.com/CursorTouch/Windows-MCP) 上增加一个面向单个前台窗口的 MCP 服务。适合 Windows 客户端的可恢复操作、表单检查和回归测试。首版支持 Windows 10/11 x64、CPython 3.14，仍处于实验阶段。

一个典型问题是，模型看见了“已知晓”，上游也返回了“已点击”，于是把工单记成已结案。这里将三个结果分开返回。工具调用是否返回、界面上是否出现指定变化、业务是否完成，各自需要证据。最后一项默认保留为 `null`。

| 操作前 | 输入并下滚一格 | 清空并恢复 |
|:---:|:---:|:---:|
| ![空白搜索框和第 1 行](docs/demo/01-before.png) | ![输入检查2048，首行变为第 4 行](docs/demo/02-typed-scrolled.png) | ![恢复视图、空框和第 1 行](docs/demo/03-restored.png) |

上面是实际 Windows MCP 截图。独立的 WinForms 练习窗口核对了随机标题、视图、焦点、文本和首行索引。[查看逐步记录](docs/demo/report.json)。

## 快速开始

在已解锁的交互式桌面，用普通权限 PowerShell 执行。需要 [Git](https://git-scm.com/) 和 [uv](https://docs.astral.sh/uv/getting-started/installation/)。`uv sync` 会按锁文件创建项目专用环境。

```powershell
git clone https://github.com/Meow1939/better-windows-mcp.git
Set-Location better-windows-mcp
uv sync --locked --python 3.14
.\.venv\Scripts\better-windows-mcp.exe start
.\.venv\Scripts\better-windows-mcp.exe doctor
```

`start` 会检查受支持的本机会话，验证真实监听进程、匿名拒绝、工具清单和只读调用。若没有匹配的会话，才启动本机服务。看见 `reused: true` 代表复用了已存在的实例，实际权限和工具可能比默认范围更大，请先检查 `doctor`。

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
| `observe` | 操作前或状态不明 | 默认按目标窗口筛选 UIA 控件树，生成 60 秒内有效的一次性 `revision`。可选 `vision` 和 `ocr` |
| `act` | 只执行一步 | `click`、`type`、`clear`、`scroll_down`、`scroll_up`。执行前重读，核对焦点、位置、落点、权限和控件树，之后回读 |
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

```powershell
.\.venv\Scripts\better-windows-mcp.exe doctor --schemas
.\.venv\Scripts\better-windows-mcp.exe stop
```

服务只监听 `127.0.0.1` 随机端口，不安装开机任务，不设置固定结束时间。`stop` 只停止本项目托管的服务。桌面控制权的空闲释放与 HTTP 服务生命周期分开处理。

仅在确有需要、明确授权且信任本机环境时，使用 `start --admin`，本人确认 UAC。新建实例默认提供 8 个上游工具。显式加 `--all-tools` 才请求完整工具集，包含 PowerShell、文件和注册表操作。**同账户的其他程序也可能调用管理员端点。** 使用前阅读[安全说明](SECURITY.md)。提供 [启动脚本](scripts/start.ps1)、[停止脚本](scripts/stop.ps1)和[只读 Python 客户端示例](examples/inspect_server.py)。

## 验证与贡献

```powershell
uv run --no-sync python -m unittest discover -s tests -v
uv run --no-sync ruff check src tests
uv run --no-sync ruff format --check src tests
uv build --wheel
```

[测试说明](docs/validation.md)区分了真实操作、模拟故障和未覆盖环境。[Windows CI 模板](examples/windows.yml)可用于基础和 OCR 两种依赖组合。提交问题时请给出可复现的最小步骤、版本和脱敏结果，删去凭据、账号、业务原文与桌面截图中的无关内容。

本项目独立开发，依赖上游 Windows-MCP 的工具和桌面控制机制，与上游团队没有隶属关系。
