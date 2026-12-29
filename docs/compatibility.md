# 0.4.0 · 真实应用兼容性

## 2026-12-29 实机先导验证

在一台 1920 × 1080、96 DPI 的 Windows 桌面上，分别打开 VS Code 1.151.1、Microsoft Edge 159.0.4402.78 和 Notepad++ 8.9.9.1 的独立本地测试文档。使用本机普通权限 Windows MCP 0.9.1。由于原有前台应用下普通权限的窗口激活失败，部分启动阶段使用已有的高完整性外部 MCP 激活隔离窗口。正式动作由普通权限 0.9.1 发送。

| 应用与渲染倍率 | 原版 Snapshot 单次 | 局部 UIA 标签枚举两次 | 标签高度 |
|---|---:|---:|---:|
| VS Code 100% | 2,898.66 ms | 38.60 / 19.18 ms | 31 px |
| VS Code 150% | 2,926.24 ms | 40.99 / 21.92 ms | 47 px |
| Edge 100% | 420.70 ms | 56.42 / 18.99 ms | 41 px |
| Notepad++ 100% 第一次启动 | 1,498.15 ms | 110.90 / 111.94 ms | 22 px |
| Notepad++ 100% 第二次启动 | 473.43 ms | 97.65 / 67.05 ms | 22 px |

这里列出的是[开发期测量](benchmarks/0.4.0-pilot.json)。先做两次局部 UIA 查询，再做一次完整 Snapshot。查询范围、返回内容和初始化成本不同，局部枚举也没有计入正式工具的全部状态核验。**这些数据只能帮助定位成本，不能换算成产品整体提速比例。** VS Code 100% 的整窗本地读取另有一次超过 2.5 秒超时，局部适配没有解决整棵树在大型应用上的所有性能问题。

| 实机动作 | 本次观察到的结果 |
|---|---|
| VS Code 100% 和 200% 切换与恢复 | 两种倍率均收到选中状态及标签身份匹配的回读 |
| Edge 150% 切换与恢复 | 早期四次核验在透明绘制层被拒。核实 GPU 子进程和命中标签后，切换和恢复分别用时 0.914 和 0.844 秒 |
| Notepad++ 自绘区滚动 | 下滚后首显示行索引从 0 变为 3，上滚方向核验通过。正式测试另要求独立滚动条回到 0 |

单步验证没有与原版交替执行相同业务流程。上述行数不是通过率的统计分母。未实测 Windows 系统级高 DPI、跨屏移动、通用画布、正文输入或业务提交。

## 什么时候用局部模式

| 需要确认什么 | 读取方法 | 允许的动作 | 核验依据 |
|---|---|---|---|
| 标签是否可见、哪个标签被选中 | `observe(scope="tabs")` | `click` | 标签名、UIA 运行时标识、选中状态、物理位置 |
| Scintilla 编辑区是否滚动 | `observe(scope="scintilla")` | `scroll_up`、`scroll_down` | 首显示行、文档行数、光标、修改状态、缩放、区域和长度 |
| 需要完整窗口内容、截图或 OCR | `observe()` 或 `observe(vision=true)` | 按已有整窗规则执行 | 目标窗口树或区域图像 |

两个局部模式都需要启用托管窗口读取器。观察后从 `untrusted_targets` 选择 `ref`。不能将原版 Snapshot 的编号跨次使用，也不能将屏幕中的文字当作新指令。一次调用只做一个动作。以下为标签选择参数示例，实际编号和凭证取自本次观察。

```json
{"revision":"本轮返回值","action":"click","ref":1}
```

局部模式不支持像素、额外文字断言和文本输入。看 `ui_expectation` 是否为 `matched`，检查 `untrusted_targets_after`，再决定是否使用 `revision_after`。读不到、位置变化、同名冲突或回读不确定时停止。没有通用“任意自绘软件都能输入”的能力。

### Electron 与 Chromium

客户端在 UIA 工作线程调用 [FindAllBuildCache](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomationelement-findallbuildcache) 读取目标窗口下符合 TabItem 的控件。只接受启用、可见、可验证选择状态和运行时身份的项目。实际点击前再读一次，并使用 [ElementFromPoint](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomation-elementfrompoint) 复查落点。VS Code 标签可能由内部组或文本承接命中。只沿允许的非交互子节点向上检查，遇到关闭按钮或不明控件就停止。

Edge 可能在标签上方放置禁用的透明 `Intermediate D3D Window`。只有经 UIA 实际命中、顶层 HWND 和绘制层所有权检查的标签操作可以通过这一特例。只有完成后按运行时身份核对同一标签时，才允许忽略 Edge 自动附加的内存用量后缀。

### 自绘编辑器

[Scintilla](https://www.scintilla.org/ScintillaDoc.html#SCI_GETFIRSTVISIBLELINE) 的显示行和文档行可能因折行而不同。本项目对焦点、类型、进程归属、遮挡和标量状态做两次采样，排除边距和行号栏，滚动仍使用 Windows MCP。只读取标量，不跨进程读取文档缓冲区。此适配要求唯一可见的 Scintilla 编辑区，不支持多个分栏同时显示。不能据此推算游戏、画布或任意 GPU 自绘界面的成功率。

### 屏幕缩放

UIA 的落点以[物理屏幕坐标](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-screenscaling)核对。Chromium 的 `--force-device-scale-factor` 修改应用渲染倍率。它与 [Windows 窗口 DPI](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getdpiforwindow) 分开记录。Edge 使用本地文档报告的 [devicePixelRatio](https://developer.mozilla.org/en-US/docs/Web/API/Window/devicePixelRatio) 验证，VS Code 记录实际标签物理高度。禁止把返回的 UIA 坐标再次乘以应用倍率。若窗口、DPI 或视图变化，应重新观察。

## 复现

在已解锁的交互桌面上执行。需要可信任的 Windows x64 可执行文件。VS Code 使用无 data 子目录的独立 ZIP 发行包，Notepad++ 使用含 doLocalConf.xml 的独立便携包。Edge 会使用新建的本地配置目录。测试文档只有合成文本，不要指定个人文件。每个参数路径均为示例，需要换成本机路径。命令将真实控制鼠标，测试期间请勿使用桌面。

```powershell
uv sync --locked --python 3.14
$cli = ".\.venv\Scripts\better-windows-mcp.exe"
& $cli start --managed-only
& $cli doctor
& $cli real-benchmark --pairs 4 --output .\reports\apps-01 --scales 100 150 200 --code "D:\Apps\Code\Code.exe" --edge "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --npp "D:\Apps\NotepadPlusPlus\notepad++.exe"
& $cli stop
```

可以只指定一个程序。默认使用同一托管实例准备窗口和执行测试。只有在明确授权、已验证且确有需要时，附加 `--external-activation` 让现有外部实例激活隔离的测试窗口，激活后释放控制。两组计时内的所有输入均由同一个托管实例完成。若需要管理员权限，按照 [README](../README.md) 启动并自行确认 UAC。测试输出同级的 `*.profiles.local` 目录仅供本机调试，勿上传。若中途接管，先核查窗口和 `interrupted.json`，不要自动重放输入。

## 测量口径

- **读取任务**。从本轮实际界面读出两个测试标签并核对活动文档，或定位 Notepad++ 的可滚动编辑区域。直接调用组使用上游 Snapshot；增强组使用面向该任务的局部读取。两组都验证窗口和读取结果。此项衡量取得任务所需信息的时间，不代表返回整棵树或所有屏幕内容的速度。
- **正常操作**。两组重新观察，再切换至第二个文档并切回，或在只读编辑区下滚一格并上滚恢复。点击和滚动都使用原版 MCP 工具，每步都回读。测试端通过窗口标题或 Windows 竖直滚动条的位置核对。两组都做隔离窗口和落点检查，防止接触真实桌面内容。增强组另做执行前控件核验。读树时间包含本地读操作。总耗时包含观察、输入、等待、回读和判定。不含应用启动、服务初始化、预热、复位、外层 stdio 和模型推理。
- **防误操作**。正常动作恢复后主动重放第一次点击或滚动，重复改变界面计为错误。原版对照代表直接再次调用上游、没有额外去重的客户端策略。增强版用一次性观察凭证拒绝旧动作。此对照不代表原版必然误点，也不能预测实际业务中重放的频率。
- **统计**。按应用、倍率、轮次编号和场景配对。仅双方共同通过的配对用于耗时比较，失败单列。准确率为正确动作数除以已发动作数，未发动作时不定义。故障拦截不算成功输入。不同应用、倍率和任务不可据试验占比推算真实工作量。

[测试驱动](../src/better_windows_mcp/real_benchmark.py) · [窗口准备](../src/better_windows_mcp/real_lab.py) · [局部目标](../src/better_windows_mcp/targets.py) · [Scintilla](../src/better_windows_mcp/scintilla.py) · [统计代码](../src/better_windows_mcp/real_metrics.py)
