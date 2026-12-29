[CmdletBinding()]
param([switch]$Admin, [switch]$AllTools, [switch]$ManagedOnly)
$ErrorActionPreference = 'Stop'
$python = Join-Path $PSScriptRoot '..\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Run uv sync --locked --python 3.14 first.' }
$arguments = @('-I', '-m', 'better_windows_mcp', 'start')
if ($Admin) { $arguments += '--admin' }
if ($AllTools) { $arguments += '--all-tools' }
if ($ManagedOnly) { $arguments += '--managed-only' }
& $python @arguments
exit $LASTEXITCODE
