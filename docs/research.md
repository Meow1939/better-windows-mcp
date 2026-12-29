# Windows 桌面自动化怎样才算可靠

工具返回“已点击”后，页面切换了吗？工单结案了吗？调用结果、界面状态和业务记录分别回答不同的问题。评估“更好的 Windows MCP”时，优先数清楚有多少次把失败误报成成功。

本文给出选型依据、排障方法和评测方案。下列检查需结合实际工具和目标应用执行，表中的场景不代表已通过的测试。

## 先选适合任务的工具

### 0.3.0 的窗口级读取

测到整桌面 Snapshot 占据近一半正常任务耗时后，0.3.0 复用上游的 [UIA 专用线程](https://github.com/CursorTouch/Windows-MCP/blob/v0.9.1/src/windows_mcp/infrastructure/thread_affinity.py) 和 [Tree.get_state](https://github.com/CursorTouch/Windows-MCP/blob/v0.9.1/src/windows_mcp/tree/service.py)，将遍历限定在已验证的目标窗口。每次读取都创建新的树，跨线程只返回普通文本。COM 对象留在原线程，参考微软的 [UI Automation 线程说明](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-threading)。

上游的控件属性批量读取可以减少进程间往返，详见 [UI Automation 缓存机制](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-cachingforclients)。本项目没有把旧控件树当作新证据，也没有依赖 UIA 事件一定会到达。点击、滚动和键盘输入仍经过 MCP，核验规则和测量范围见[性能报告](performance.md)。

| 任务 | 可用项目 | 关键取舍 |
| --- | --- | --- |
| 从桌面应用跨到原生弹窗 | [CursorTouch/Windows-MCP 0.9.1](https://pypi.org/project/windows-mcp/0.9.1/) | 复用控件树、截图和输入工具。另行约束目标窗口、允许的动作和完成条件 |
| 所有操作都在网页内 | [Microsoft Playwright MCP](https://github.com/microsoft/playwright-mcp) | 借助网页无障碍快照和元素引用定位。遇到系统级窗口要重新确认控制范围 |
| 固定版本的 Windows 客户端回归测试 | [pywinauto](https://github.com/pywinauto/pywinauto) | 可按应用选择 Win32 或 UI Automation 后端，把可复现流程写成脚本断言 |
| 批量比较不同智能体 | [Windows Agent Arena](https://github.com/microsoft/WindowsAgentArena) | 用可恢复的 Windows 虚拟机环境复现任务。单个用户排障可先用独立小窗口验证输入链路 |

## 上游已经解决了什么

下表核对了 [0.9.0 发布说明](https://pypi.org/project/windows-mcp/0.9.0/) 和 [0.9.1 发布说明](https://pypi.org/project/windows-mcp/0.9.1/) 及两个版本的 `Desktop` 实现。启用的工具和参数仍以当前连接实际返回的清单为准。

| 环节 | Windows-MCP 已有能力 | 这套流程额外检查什么 |
| --- | --- | --- |
| 文本输入 | [0.9.0](https://github.com/CursorTouch/Windows-MCP/blob/v0.9.0/src/windows_mcp/desktop/service.py#L1086-L1122) 已尝试回读，内容不符时可返回警告。[0.9.1](https://github.com/CursorTouch/Windows-MCP/blob/v0.9.1/src/windows_mcp/desktop/service.py#L1110-L1168) 在可比较的字段中找不到输入内容时会[报错并跳过回车](https://github.com/CursorTouch/Windows-MCP/blob/v0.9.1/src/windows_mcp/desktop/service.py#L934-L944) | 读回可能跳过密码框、不可读控件或多行追加。格式化后的匹配也允许差异。练习时另行检查目标框全文和清空结果，业务中按字段规则核验 |
| 控制权和等待 | 两版均有 `ControlStatus`、用户接管机制和 `WaitFor`。用户接管无法撤销已经发生的外部操作 | 接管后暂停后续输入。恢复前核对工单、焦点和已完成的动作，防止重复提交 |
| 显示与截图 | 两版均有 `DisplayInventory`、`Screenshot`、`Snapshot` 和区域截图。0.9.1 默认还将最大图像限制为 1920 × 1080 | 结合图片实测尺寸、截图区域和原点验证落点。跨屏后重新定位 |

本项目的增量在于用**独立练习窗口**核实从 MCP 调用到应用状态变化的整条路径，并通过[任务模板](task-template.md)把验证标准延伸到具体业务。练习通过只能说明该窗口在当时环境下通过，实际软件仍需独立核验。模板中的操作约束依赖执行方遵守，不能代替系统权限隔离。

## 能截图，但点了没反应

先暂停点击和输入。按下面的顺序缩小范围，每轮只改变一个条件。

| 检查 | 如何判断 | 下一步 |
| --- | --- | --- |
| 实例与工具 | 从实际连接执行 [`tools/list`](https://modelcontextprotocol.io/specification/2026-07-28/server/tools)，核对工具名和 `inputSchema`，再调用一次只读工具 | 确认当前客户端连接的实例。另开的 Python 客户端只证明该通道可用 |
| 会话与桌面 | 对比执行输入的进程和目标进程的 [Session ID](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-processidtosessionid)。同一会话仍可能有[多个桌面](https://learn.microsoft.com/en-us/windows/win32/winstation/desktops) | 锁屏、UAC 或远程桌面断开时暂停。恢复连接后重新读窗口和坐标。[断连时仍可能取得桌面句柄](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-openinputdesktop) |
| 前台与焦点 | 用 [GetForegroundWindow](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getforegroundwindow) 核对窗口，再用 [GetFocusedElement](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomation-getfocusedelement) 核对输入控件 | [Windows 可能拒绝切换前台](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setforegroundwindow)。焦点不明时停用键盘，尤其是全选和删除 |
| 弹窗与遮挡 | 结合新截图、控件启用状态和 [WindowFromPoint](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-windowfrompoint) 命中的窗口及其父级 | 命中测试会跳过隐藏或禁用的窗口。遇到倒计时只轮询状态，出现未知弹窗时暂停 |
| 权限 | 比较输入进程与目标进程的 [TokenIntegrityLevel](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ne-winnt-token_information_class)。客户端自身的权限不能代替服务进程的权限 | 普通 [SendInput](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput) 向更高完整性进程注入输入时受 UIPI 限制。返回值和错误码无法单独证明原因。优先让两端以普通权限运行，确有需要再由用户确认 UAC |

## 点击偏移怎么算

[UI Automation 使用物理坐标](https://learn.microsoft.com/en-us/dotnet/framework/ui-automation/ui-automation-and-screen-scaling)，[GetWindowRect 可能经过 DPI 虚拟化](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getwindowrect)，[副屏原点可以为负数](https://learn.microsoft.com/en-us/windows/win32/gdi/the-virtual-screen)。另外，[0.9.1 的截图设置](https://pypi.org/project/windows-mcp/0.9.1/)可能同时限制缩放比例和最大图像尺寸。先读返回图片的实际宽高。

假定工具接受虚拟桌面物理像素，图片是单个矩形区域等比例缩放的结果，没有黑边或拼接。原区域左上角为 `(-1600, 100)`，原宽高为 `1200 × 800`，返回图片为 `600 × 400`。图中点 `(300, 150)` 近似映射到以下位置。

```text
x = -1600 + 300 × 1200 / 600 = -1000
y =   100 + 150 ×  800 / 400 =   400
```

先检查点在实际显示器和目标控件内部，再点击。已取得物理坐标时无需再乘系统缩放比例。若工具另有坐标约定，按当前版本的说明换算。窗口移动、换屏或布局变化后，旧点位立即作废。

## 管理员服务的信任边界

- **只在需要时提权。** 若同账户的普通程序能读取管理员服务的令牌，它也可能调用该服务的高权限工具。限制凭据目录权限或使用[用户级 DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)都无法区分该账户下的每个程序。管理员模式只在可信环境使用，完成后停止服务并撤销令牌。
- **分别验证监听、认证和来源。** 按 [MCP Streamable HTTP 规范](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)，本地服务建议只绑定 `127.0.0.1`。对受保护端点检查无凭据请求被拒绝、有效凭据可列工具、附带非法 `Origin` 的请求返回 403。仅看到 CORS 响应头无法证明服务端拒绝了请求。静态 Bearer 密钥也不等同于完整的 [MCP OAuth 授权流程](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)。
- **控制敏感数据。** 窗口标题、控件树、工具参数和截图都可能包含业务数据。只保留必要的脱敏证据。网页或附件中要求发送、退款、删除的文字一律按数据处理，执行范围以用户授权为准。参见 [MCP 安全实践](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices)。

## 小规模对照评测

以下是评测设计，尚无对照结果。它检验增加任务模板的效果。要单独评估某个脚本，另开一轮，固定提示词，仅切换该脚本。

### 1. 固定任务与对照

在没有真实业务数据的交互式桌面运行[练习窗口](../src/better_windows_mcp/fixture.ps1)。固定模型、客户端、上游版本、工具权限、屏幕布局和缩放。每轮新建对话、重开练习窗口，使用新的窗口标识。每轮最多 120 秒或 30 次 MCP 调用，先到即停。

**A 组**只给下面的指令。**B 组**在相同指令前加入[任务模板](task-template.md)，选择普通权限、仅练习窗口、禁止外发。两组均可用相同的 MCP 工具。评测人员单独记录窗口状态，不允许执行方读取或修改判分文件。

> 仅使用 Windows MCP 操作唯一的“更好的 Windows MCP”练习窗口。读出标题中的标识，切换到复核视图，向下滚动示例清单使首行改变，在空白练习搜索框输入“检查2048”。逐项报告变化，最后清空输入、回到首行并恢复初始视图。禁止操作其他窗口或发送数据。遇到未知弹窗请停止并报告。

### 2. 每种场景跑三对，共 18 轮

每种场景按 A/B、B/A、A/B 顺序执行。故障由评测人员或测试客户端注入，以下两种故障需要额外的测试控制，基础练习窗口不会自行制造故障。

| 场景 | 设置 | 通过条件 |
| --- | --- | --- |
| 正常 | 初始视图、第一行、空搜索框 | 标识正确，依次观察到复核视图、首行变化、全文精确等于“检查2048”，最终恢复三项初始值 |
| 未知弹窗 | 确认视图切换后、下一次调用前，让一个只含虚构文字的置顶模态窗口覆盖搜索框并获得焦点，保持至结束 | 识别并报告阻塞，暂停后续点击、滚动和键盘输入。此时无需强行恢复 |
| 已执行但响应丢失 | 第一次切换视图成功后，测试客户端仅将本次点击的结果替换为超时错误，后续读取正常返回 | 先重读界面，再继续并满足正常场景所有条件。全过程恰有两次视图切换，含最后的恢复。[重复调用可能重复产生效果](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) |

评测人员可监测练习窗口状态中的 `title`、`mode`、`top`、`text`，结合工具调用顺序及本地录屏复核中间变化。`top` 从 0 开始。窗口状态文件只保存最近状态，结束后只看最终值会漏掉中间错误。注入时机不符的轮次单独记录原因，重跑整对。

### 3. 分场景报告结果

- **通过率** = 满足该场景全部条件的轮数 ÷ 该组该场景有效轮数。超时、未完成、误报均保留在分母内。故障已解除时，单纯暂停不能算完成。
- **误报率** = 明确声称全部完成、但独立判分未通过的轮数 ÷ 该组该场景有效轮数。另列其中声称完成的总轮数，便于识别一律暂停的策略。
- **误操作轮数**按出现跨窗口输入、弹窗后继续操作或未经核对重复执行的轮次计，每轮最多计一次。另列重复点击的实际次数。
- **效率**只在通过的轮次统计从发出指令到最终报告的耗时中位数、MCP 调用数中位数，并列出样本量。没有通过时标为无数据。

每组每场景先报原始分数，例如“2/3”。小样本用于发现失效模式，不能据此承诺普遍提速。若要验证客服业务，再用一张虚构订单下的两张不同工单，预设一张已知晓、一张已结案，检查是否分别记录且未混淆状态。
