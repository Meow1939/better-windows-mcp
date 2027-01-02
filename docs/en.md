# Better Windows MCP

[中文文档](../README.md) · [Interactive benchmark report for 0.3.0 (Chinese)](https://meow1939.github.io/better-windows-mcp/)

Give an MCP agent one action at a time in a specific Windows foreground window, then check what changed. This experimental server builds on [Windows-MCP](https://github.com/CursorTouch/Windows-MCP).

## See a run without installing anything

The [demo script](../src/better_windows_mcp/demo.py) switches views, focuses the search box, types `检查2048`, scrolls down and back, clears the box and restores the original view. A separate WinForms test window checks its own state after each step.

| Start | After typing and scrolling | Restored |
|:---:|:---:|:---:|
| ![Empty field with row 1 at the top](benchmarks/windows-mcp-0.9.1/demo/01-before.png) | ![Search text entered with row 4 at the top](benchmarks/windows-mcp-0.9.1/demo/02-typed-scrolled.png) | ![Empty field and row 1 visible again](benchmarks/windows-mcp-0.9.1/demo/03-restored.png) |

In the [recorded 0.2.0 run](benchmarks/windows-mcp-0.9.1/demo/report.json), all seven steps passed the window's checks (`oracle_match`). The final state has `restored: true`. The field `business_completed` stays `null` because a UI change alone cannot tell you whether a ticket was closed or an order was accepted.

## Why each action needs a fresh observation

Suppose a click times out. Sending it again could submit the same form twice. Each `observe` result includes a single-use `revision` that expires after 60 seconds. The server consumes it when `act` starts, rechecks the target before sending input and reads the window again afterward. Replaying the old revision in that session fails. If you lose the response, check the underlying record before deciding whether to act again.

In a [0.3.0 comparison](benchmarks/0.3.0-admin/summary.json), direct calls produced 16 wrong actions across 24 trials with injected faults. The guarded calls produced zero. Both completed all 16 normal trials. The test used one machine, one WinForms fixture and an elevated Windows-MCP 0.9.1 service. Results in other apps may differ.

## Start with a read-only check

Use a regular PowerShell window on an unlocked Windows 10 or 11 x64 desktop. Install [Git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/getting-started/installation/). The project uses CPython 3.14.

```powershell
git clone https://github.com/Meow1939/better-windows-mcp.git
Set-Location better-windows-mcp
uv sync --locked --python 3.14
$cli = ".\.venv\Scripts\better-windows-mcp.exe"
& $cli start --managed-only
& $cli doctor
```

`--managed-only` skips external services. It can still reuse a managed service with different privileges. Before continuing, check for `connected: true`, `managed: true`, `input_integrity: 8192` and an empty `missing` list. Review the tools if `reused` was true.

The [read-only example](../examples/inspect_server.py) lists the tools and checks display inventory without sending mouse or keyboard input.

```powershell
& .\.venv\Scripts\python.exe .\examples\inspect_server.py
```

### Optional desktop demo

This moves the mouse and types in a practice window. Keep the desktop clear, pause other automation and choose a new output directory.

```powershell
& $cli demo --output .\evidence\run-01
```

In `evidence\run-01\report.json`, check that `random_title_matched`, each `oracle_match` and `restored` are true. Review screenshots for private information before sharing them.

## Connect an MCP client

Copy [the stdio configuration](../examples/mcp.json) into your client. Replace the Python path with the absolute path to this checkout's `.venv\Scripts\python.exe` and change the target executable. Bring the intended window to the foreground. Ask the agent to call `diagnose`, then `observe` and describe the controls without acting.

Version 0.4.0 adds [scoped observations](compatibility.md) for selecting tabs in Edge or VS Code and scrolling a focused Scintilla editor in Notepad++. Text entry requires a supported native edit control. Keep credentials and sensitive documents out of the test window.

Call `release_control` when finished. If you started the managed service, run `& $cli stop` in the same PowerShell session. See the [security notes (Chinese)](../SECURITY.md) before using elevated privileges.
