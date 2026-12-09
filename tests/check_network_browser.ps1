$ErrorActionPreference = 'Stop'

$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = (Resolve-Path (Join-Path $repo '.venv\Scripts\python.exe')).Path
$fixture = (Resolve-Path (Join-Path $PSScriptRoot 'network_visual_fixture.py')).Path
$capture = (Resolve-Path (Join-Path $PSScriptRoot 'capture_network_ui.cjs')).Path
$chrome = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
$node = (Get-Command node).Source
$chromeDirectory = Join-Path $env:TEMP ('lg-network-cdp-' + [guid]::NewGuid().ToString('N'))
$server = $null
$browser = $null

try {
    if (-not (Test-Path -LiteralPath $chrome)) { throw 'Chrome is unavailable' }
    foreach ($port in @(18765, 18766)) {
        if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
            throw "Port $port is already in use; no process was stopped"
        }
    }
    $server = Start-Process -FilePath $python -ArgumentList ('"' + $fixture + '"') -WorkingDirectory $repo -PassThru -WindowStyle Hidden
    $ready = $false
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        try {
            $null = Invoke-WebRequest 'http://127.0.0.1:18765/network' -TimeoutSec 1
            $ready = $true
            break
        } catch { Start-Sleep -Milliseconds 250 }
    }
    if (-not $ready) { throw 'Fixture did not start' }

    $browser = Start-Process -FilePath $chrome -ArgumentList @(
        '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
        '--remote-debugging-port=18766', '--remote-allow-origins=*',
        ('--user-data-dir="' + $chromeDirectory + '"'), 'about:blank'
    ) -PassThru -WindowStyle Hidden
    $ready = $false
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        try {
            $null = Invoke-WebRequest 'http://127.0.0.1:18766/json/list' -TimeoutSec 1
            $ready = $true
            break
        } catch { Start-Sleep -Milliseconds 250 }
    }
    if (-not $ready) { throw 'Chrome DevTools did not start' }

    foreach ($width in @(390, 1440)) {
        $screenshot = Join-Path $env:TEMP "lg-network-m751-$width.png"
        $result = & $node $capture $width $screenshot
        if ($LASTEXITCODE -ne 0) { throw "Browser capture failed at $width px" }
        $state = $result | ConvertFrom-Json
        if ($state.width -ne $width -or $state.scrollWidth -gt $width -or
            $state.active -ne 'network' -or $state.rxLines -lt 2 -or $state.txLines -lt 2 -or
            -not $state.initial.empty -or -not $state.initial.speedEmpty -or
            -not $state.initial.checkEnabled -or
            -not $state.duringDiagnostics.quickDisabled -or
            -not $state.duringDiagnostics.extendedDisabled -or
            -not $state.duringSpeed.quickDisabled -or
            -not $state.duringSpeed.extendedDisabled -or
            -not $state.duringSpeed.diagnosticsDisabled -or
            $state.diagnostics -ne 18 -or -not $state.finished -or
            -not $state.routeChanged -or -not $state.twitch401 -or -not $state.expanded -or
            $state.passiveRx -ne '4' -or -not $state.speedFinished -or
            $state.speedSources -ne 3 -or $state.speedProgress -notmatch '3 из 3' -or
            $state.speedValues[0] -notmatch '137,91' -or $state.speedValues[1] -notmatch '15,69' -or
            $state.speedValues[2] -notmatch '24,41' -or -not $state.favicon) {
            throw "Unexpected graph at $width px: $result"
        }
        Write-Output "$width px: $result; screenshot: $screenshot"
    }
} finally {
    if ($server) {
        $owned = Get-CimInstance Win32_Process -Filter "ProcessId = $($server.Id)" -ErrorAction SilentlyContinue
        if ($owned -and $owned.CommandLine -like '*network_visual_fixture.py*') {
            Stop-Process -Id $server.Id -Force -ErrorAction SilentlyContinue
        }
    }
    if ($browser) {
        Get-CimInstance Win32_Process -Filter "Name = 'chrome.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -like "*$chromeDirectory*" } |
            ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    }
}
