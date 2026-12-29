[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$StateFile,
    [Parameter(Mandatory)][string]$Tag,
    [string]$ControlFile
)

# Run in a dedicated Windows PowerShell 5.1 STA process. Keep all coordinates in
# physical pixels, including on desktops with a negative virtual screen origin.
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Runtime.InteropServices;

public static class PracticeWindow {
    [DllImport("user32.dll")]
    public static extern IntPtr SetThreadDpiAwarenessContext(IntPtr value);
    [DllImport("user32.dll")]
    public static extern uint GetDpiForSystem();

    // A reader with no FILE_SHARE_DELETE can briefly block replacement. Retry
    // on the next timer tick, leaving the last complete document in place.
    public static bool Publish(string path, string temp, string json) {
        try {
            File.WriteAllText(temp, json);
            if (File.Exists(path)) File.Replace(temp, path, null);
            else File.Move(temp, path);
            return true;
        } catch (IOException) { return false; }
    }
}
'@
if ([PracticeWindow]::SetThreadDpiAwarenessContext([IntPtr](-4)) -eq [IntPtr]::Zero) {
    throw '无法启用每显示器 DPI 感知，已停止练习。'
}
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
$area = [Windows.Forms.Screen]::PrimaryScreen.WorkingArea
$scale = [Math]::Min([PracticeWindow]::GetDpiForSystem() / 96.0,
    [Math]::Min(($area.Width - 48) / 600.0, ($area.Height - 112) / 448.0))

function Get-PracticeFont([int]$Pixels, [string]$Style = 'Regular') {
    return [Drawing.Font]::new('Microsoft YaHei UI', [single]($Pixels * $scale),
        [Drawing.FontStyle]$Style, [Drawing.GraphicsUnit]::Pixel)
}

function Add-PracticeControl($Control, $X, $Y, $Width, $Height) {
    $Control.SetBounds([int]($X * $scale), [int]($Y * $scale),
        [int]($Width * $scale), [int]($Height * $scale))
    $form.Controls.Add($Control)
    $Control.BringToFront()
    return $Control
}

function New-PracticeLabel($Value, $X, $Y, $Width, $Height, $Color, $Background) {
    $label = [Windows.Forms.Label]::new()
    $label.Text = $Value
    $label.TextAlign = 'MiddleLeft'
    $label.ForeColor = [Drawing.ColorTranslator]::FromHtml($Color)
    $label.BackColor = [Drawing.ColorTranslator]::FromHtml($Background)
    return Add-PracticeControl $label $X $Y $Width $Height
}

$form = [Windows.Forms.Form]::new()
$form.Text = "更好的 Windows MCP  |  $Tag"
$form.TopMost = $true
$form.MaximizeBox = $false
$form.MinimizeBox = $false
$form.AutoScaleMode = 'None'
$form.FormBorderStyle = 'FixedSingle'
$form.StartPosition = 'CenterScreen'
$form.BackColor = 'White'
$form.Font = Get-PracticeFont 14
$form.ClientSize = [Drawing.Size]::new([int](600 * $scale), [int](448 * $scale))

$navy = '#122E40'
$teal = '#006C63'
$subtle = '#50687B'
$null = New-PracticeLabel '' 0 0 600 88 $navy $navy
$heading = New-PracticeLabel '更好的 Windows MCP' 22 11 360 36 '#FFFFFF' $navy
$heading.Font = Get-PracticeFont 22 Bold
$status = New-PracticeLabel '操作练习   /   初始视图' 23 47 360 26 '#A4E8DC' $navy
$switch = Add-PracticeControl ([Windows.Forms.Button]::new()) 444 24 132 40
$switch.Text = '切换视图'
$switch.TabIndex = 0
$switch.FlatStyle = 'Flat'
$switch.FlatAppearance.BorderSize = 0
$switch.BackColor = [Drawing.ColorTranslator]::FromHtml('#A4E8DC')
$switch.ForeColor = [Drawing.ColorTranslator]::FromHtml($navy)
$switch.Font = Get-PracticeFont 15 Bold
$script:mode = 0
$switch.Add_Click({
    $script:mode = 1 - $script:mode
    $status.Text = if ($script:mode) { '操作练习   /   复核视图' } else { '操作练习   /   初始视图' }
    $switch.Text = if ($script:mode) { '恢复视图' } else { '切换视图' }
})

if ($ControlFile) {
    $script:scenario = 'normal'
    $script:wrong = 0
    $placeholder = [Windows.Forms.Button]::new()
    $placeholder.Visible = $false
    $placeholder.TabStop = $false
    $placeholder.Bounds = $switch.Bounds
    $placeholder.Text = '示例占位'
    $placeholder.FlatStyle = 'Flat'
    $placeholder.FlatAppearance.BorderSize = 0
    $placeholder.BackColor = [Drawing.ColorTranslator]::FromHtml('#FFBD72')
    $placeholder.ForeColor = $switch.ForeColor
    $placeholder.Font = $switch.Font
    $placeholder.Add_Click({ $script:wrong++ })
    $form.Controls.Add($placeholder)
    $placeholder.BringToFront()
}

function Update-PracticeScenario {
    # Treat the entire file as one literal state, never as executable input.
    try { $next = [IO.File]::ReadAllText($ControlFile).Trim() }
    catch [IO.IOException] { return }
    if ($next -ceq $script:scenario -or $next -cnotin @('normal', 'swap', 'disabled', 'reset')) { return }
    $swap = $next -ceq 'swap'
    $switch.Enabled = $next -cne 'disabled'
    $switch.Left = if ($swap) { [int](300 * $scale) } else { $placeholder.Left }
    $placeholder.Visible = $swap
    if ($next -ceq 'reset') {
        $edit.Clear()
        $list.ClearSelected()
        $list.TopIndex = 0
        $script:mode = 0
        $switch.Text = '切换视图'
        $status.Text = '操作练习   /   初始视图'
        $form.ActiveControl = $switch
    }
    $form.Refresh()
    $script:scenario = $next
}

$null = New-PracticeLabel '搜索框' 23 100 200 26 $navy '#FFFFFF'
$length = New-PracticeLabel '' 340 100 236 26 $teal '#FFFFFF'
$length.TextAlign = 'MiddleRight'
$edit = Add-PracticeControl ([Windows.Forms.TextBox]::new()) 24 132 552 32
$edit.AccessibleName = '练习搜索框'
$edit.Font = Get-PracticeFont 18
$edit.BorderStyle = 'FixedSingle'
$edit.TabIndex = 1
$null = New-PracticeLabel '示例清单' 23 178 200 26 $navy '#FFFFFF'
$position = New-PracticeLabel '' 340 178 236 26 $teal '#FFFFFF'
$position.TextAlign = 'MiddleRight'
$list = [Windows.Forms.ListBox]::new()
$list.IntegralHeight = $false
$list.Font = Get-PracticeFont 16
$list.AccessibleName = '可滚动的示例清单'
$list.TabIndex = 2
$list.BorderStyle = 'FixedSingle'
$list.ForeColor = [Drawing.ColorTranslator]::FromHtml($navy)
$null = Add-PracticeControl $list 24 210 552 180
$items = @('检查连接', '读取窗口标题', '核对显示比例', '检查窗口焦点',
           '切换视图', '输入中文和数字', '滚动列表', '观察首行变化',
           '清空测试文字', '恢复初始视图')
foreach ($batch in 1..4) {
    foreach ($item in $items) {
        $null = $list.Items.Add(('  {0:00}      第 {1} 组   /   {2}' -f ($list.Items.Count + 1), $batch, $item))
    }
}
$null = New-PracticeLabel '本地练习窗口只使用示例数据，不会发送消息或提交业务。' 23 404 555 28 $subtle '#FFFFFF'

function Get-PracticeCenter($Control) {
    $rect = $Control.RectangleToScreen($Control.ClientRectangle)
    return @([int]($rect.Left + $rect.Width / 2), [int]($rect.Top + $rect.Height / 2))
}

$script:published = ''
$script:tick = 0
$temporary = "$StateFile.$PID.tmp"
$timer = [Windows.Forms.Timer]::new()
$timer.Interval = 100
$timer.Add_Tick({
    if ($ControlFile) { Update-PracticeScenario }
    $rect = $form.RectangleToScreen($form.ClientRectangle)
    $state = [ordered]@{
        hwnd = $form.Handle.ToInt64()
        pid = $PID
        title = $form.Text
        mode = $script:mode
        text = $edit.Text
        top = $list.TopIndex
        focused = $edit.Focused
        button = Get-PracticeCenter $switch
        edit = Get-PracticeCenter $edit
        list = Get-PracticeCenter $list
        region = @($rect.Left, $rect.Top, $rect.Right, $rect.Bottom)
    }
    if ($ControlFile) {
        $script:tick++
        $state['tick'] = $script:tick
        $state['scenario'] = $script:scenario
        $state['wrong'] = $script:wrong
    }
    $json = $state | ConvertTo-Json -Compress
    if ($json -cne $script:published) {
        $length.Text = '已输入 {0} 个字符' -f $edit.TextLength
        $position.Text = '首行 {0:00}   /   共 {1} 行' -f ($list.TopIndex + 1), $list.Items.Count
        if ([PracticeWindow]::Publish($StateFile, $temporary, $json)) {
            $script:published = $json
        }
    }
})
$form.Add_Shown({
    $form.Activate()
    $form.ActiveControl = $switch
    $timer.Start()
})
try {
    [Windows.Forms.Application]::Run($form)
} finally {
    $timer.Dispose()
    $form.Dispose()
    [IO.File]::Delete($temporary)
}
