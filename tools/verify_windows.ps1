param([string]$ApplicationPath = '')
$ErrorActionPreference = 'Stop'
$workspaceRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
if (-not $ApplicationPath) { $ApplicationPath = Join-Path $workspaceRoot 'dist\PixelPulse\PixelPulse.exe' }
$ApplicationPath = (Resolve-Path -LiteralPath $ApplicationPath).Path
$checkRoot = Join-Path $workspaceRoot 'build\WindowsSmoke'
New-Item -ItemType Directory -Path $checkRoot -Force | Out-Null
$report = [ordered]@{ passed = $false; minimal_path = $true; checks = @(); loaded_libraries = @(); error = '' }
$receiver = [Net.Sockets.UdpClient]::new([Net.IPEndPoint]::new([Net.IPAddress]::Loopback, 0))
$receiver.Client.ReceiveTimeout = 7000
$oscPort = ([Net.IPEndPoint]$receiver.Client.LocalEndPoint).Port
$configPath = Join-Path $checkRoot 'configured.json'
@{ schema_version=2; device_name='PixelPulse package probe'; device_address='AA:00:00:00:FA:CE';
   osc_host='127.0.0.1'; osc_port=$oscPort; publish_interval=0.2; stale_timeout=6.0 } |
    ConvertTo-Json | Set-Content -LiteralPath $configPath -Encoding utf8
function Start-PixelPulseProbe([string]$Arguments) {
    $startInfo = [Diagnostics.ProcessStartInfo]::new()
    $startInfo.FileName = $ApplicationPath
    $startInfo.Arguments = $Arguments
    $startInfo.WorkingDirectory = $checkRoot
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.WindowStyle = [Diagnostics.ProcessWindowStyle]::Hidden
    $startInfo.Environment['PATH'] = "$env:WINDIR\System32;$env:WINDIR"
    foreach ($key in @('PYTHONPATH','PYTHONHOME','QT_PLUGIN_PATH','QT_QPA_PLATFORM')) { $startInfo.Environment.Remove($key) | Out-Null }
    return [Diagnostics.Process]::Start($startInfo)
}
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class PixelPulseWindowProbe {
    public delegate bool EnumProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc lpEnumFunc, IntPtr lParam);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll", CharSet=CharSet.Auto)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder sb, int max);
    public static bool HasVisibleWindow(int targetPid, string expectedTitle) {
        bool found = false;
        EnumWindows((h, l) => {
            uint pid;
            GetWindowThreadProcessId(h, out pid);
            if (pid == targetPid && IsWindowVisible(h)) {
                var sb = new StringBuilder(256);
                GetWindowText(h, sb, 256);
                if (sb.ToString() == expectedTitle) {
                    found = true;
                    return false;
                }
            }
            return true;
        }, IntPtr.Zero);
        return found;
    }
}
"@
function Wait-PixelPulseWindow([Diagnostics.Process]$Probe, [bool]$Visible) {
    $limit = [DateTime]::UtcNow.AddSeconds(8)
    do {
        $Probe.Refresh()
        if ($Probe.HasExited) { throw ('PixelPulse exited unexpectedly: ' + $Probe.ExitCode) }
        if ([PixelPulseWindowProbe]::HasVisibleWindow($Probe.Id, 'PixelPulse') -eq $Visible) { return }
        Start-Sleep -Milliseconds 100
    } while ([DateTime]::UtcNow -lt $limit)
    throw ('Window visibility did not become ' + $Visible)
}
function Stop-PixelPulseProbe([Diagnostics.Process]$Probe, [string]$Config) {
    if (-not $Probe -or $Probe.HasExited) { return }
    $request = Start-PixelPulseProbe ('--config "' + $Config + '" --quit')
    $request.WaitForExit(5000) | Out-Null
    if (-not $Probe.WaitForExit(10000)) { $Probe.Kill(); throw 'Owned test process did not quit gracefully.' }
    if ($Probe.ExitCode -ne 0) { throw ('PixelPulse exit code: ' + $Probe.ExitCode) }
}
$primary = $null
$fresh = $null
$freshConfig = Join-Path $checkRoot ('first-' + [Guid]::NewGuid().ToString('N') + '.json')
try {
    $primary = Start-PixelPulseProbe ('--config "' + $configPath + '"')
    $addresses = @()
    for ($index=0; $index -lt 2; $index++) {
        $source = [Net.IPEndPoint]::new([Net.IPAddress]::Any,0)
        $packet = $receiver.Receive([ref]$source)
        $addresses += ([Text.Encoding]::UTF8.GetString($packet).Split([char]0)[0])
    }
    if ($addresses[0] -ne '/avatar/parameters/PixelPulse/Live' -or $addresses[1] -ne '/avatar/parameters/PixelPulse/Alive') {
        throw 'Packaged OSC publisher did not send the expected local inputs.'
    }
    Start-Sleep -Milliseconds 600
    Wait-PixelPulseWindow $primary $false
    $report.checks += 'configured startup remains hidden and publishes valid OSC addresses'
    $second = Start-PixelPulseProbe ('--config "' + $configPath + '"')
    if (-not $second.WaitForExit(8000) -or $second.ExitCode -ne 0) { throw 'Second launch did not exit into the existing instance.' }
    Wait-PixelPulseWindow $primary $true
    $report.checks += 'second launch restores the original settings window'
    # Allow the real WinRT scanner to initialize before inspecting dependencies.
    Start-Sleep -Seconds 3
    $primary.Refresh()
    $applicationRoot = Split-Path -Parent $ApplicationPath
    foreach ($module in $primary.Modules) {
        if ($module.ModuleName -match '^(python310\.dll|Qt6(Core|Gui|Widgets|Network)\.dll)$|^_winrt') {
            $inside = $module.FileName.StartsWith($applicationRoot + '\', [StringComparison]::OrdinalIgnoreCase)
            if (-not $inside) { throw ('Runtime library came from outside the package: ' + $module.ModuleName) }
            $report.loaded_libraries += $module.ModuleName
        }
    }
    if ($report.loaded_libraries -notcontains 'python310.dll' -or $report.loaded_libraries -notcontains 'Qt6Widgets.dll') {
        throw 'Expected bundled Python and Qt libraries were not loaded.'
    }
    $logPath = Join-Path $checkRoot 'pixelpulse.log'
    if ((Get-Content -LiteralPath $logPath -Raw) -match 'No module named|DLL load failed|ModuleNotFoundError|ImportError') {
        throw 'Packaged BLE import failed; see the isolated test log.'
    }
    $report.checks += 'bundled Python/Qt/WinRT load with a Windows-only PATH; no dependency import errors'
    Stop-PixelPulseProbe $primary $configPath
    $primary = $null
    $fresh = Start-PixelPulseProbe ('--config "' + $freshConfig + '"')
    Wait-PixelPulseWindow $fresh $true
    $report.checks += 'missing configuration opens first setup'
    Stop-PixelPulseProbe $fresh $freshConfig
    $fresh = $null
    $report.checks += 'packaged instances quit gracefully'
    $report.passed = $true
} catch {
    $report.error = $_.Exception.Message
    throw
} finally {
    if ($primary -and -not $primary.HasExited) { Stop-PixelPulseProbe $primary $configPath }
    if ($fresh -and -not $fresh.HasExited) { Stop-PixelPulseProbe $fresh $freshConfig }
    $receiver.Dispose()
    $report | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $workspaceRoot 'artifacts\windows-package-validation.json') -Encoding utf8
}
$report | ConvertTo-Json -Depth 5
