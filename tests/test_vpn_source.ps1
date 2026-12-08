$ErrorActionPreference = 'Stop'
$scriptPath = Join-Path $PSScriptRoot '..\tools\windows\Update-TV-VPN.ps1'
$sourceId = '7dd1bdb4162845ce9874c37fd88b9427'
$windowsId = 'fd61faf1f14347ce92ada9a6b669a0cb'
$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('tv-vpn-test-' + [guid]::NewGuid().ToString('N'))
$oldAppData = $env:APPDATA
$oldTemp = $env:TEMP
$env:APPDATA = $testRoot
$env:TEMP = $testRoot
$preferencesDir = Join-Path $testRoot 'v2RayTun.net\v2RayTun'
$preferences = Join-Path $preferencesDir 'shared_preferences.json'
$global:uploads = @()
$global:sshCalls = @()
$global:messages = @()
$global:answers = @()

function scp {
    $global:uploads += ,(Get-Content -LiteralPath $args[0] -Raw | ConvertFrom-Json)
    $global:LASTEXITCODE = 0
}
function ssh {
    $global:sshCalls += ,@($args)
    $global:LASTEXITCODE = 0
}
function Read-Host { $answer = $global:answers[0]; $global:answers = @($global:answers | Select-Object -Skip 1); return $answer }
function Write-Host { $global:messages += [string]::Join(' ', [string[]]$args) }
function Assert($condition, $message) { if (-not $condition) { throw $message } }
function Make-Profile($subscriptionId, $name, $config = $null) {
    if ($null -eq $config) { $config = '{"inbounds":[{"protocol":"socks"},{"protocol":"http"}]}' }
    return (@{ subscriptionId = $subscriptionId; remarks = $name; isEncoded = $false
        xrayFullConfig = $config } | ConvertTo-Json -Compress)
}
function Write-Preferences($items, $includeSource = $true) {
    $data = @{}
    if ($includeSource) { $data["flutter.sub_$sourceId"] = '{"name":"same"}' }
    $data["flutter.sub_$windowsId"] = '{"name":"same"}'
    foreach ($key in $items.Keys) { $data["flutter.config_$key"] = $items[$key] }
    [System.IO.File]::WriteAllText($preferences, ($data | ConvertTo-Json -Depth 20))
}
function Reset-Calls { $global:uploads = @(); $global:sshCalls = @(); $global:messages = @() }
function Expect-Refusal($items, $includeSource = $true) {
    Write-Preferences $items $includeSource
    foreach ($mode in @('sync', 'interactive')) {
        Reset-Calls
        $failed = $false
        try {
            if ($mode -eq 'sync') { & $scriptPath -SyncAll } else { & $scriptPath }
        }
        catch { $failed = $true }
        Assert $failed 'Expected refusal.'
        Assert ($global:uploads.Count -eq 0 -and $global:sshCalls.Count -eq 0) 'Refusal contacted server.'
    }
}

try {
    New-Item -ItemType Directory -Path $preferencesDir -Force | Out-Null
    foreach ($count in @(1, 3, 13)) {
        $items = @{
            manual = (Make-Profile $null 'manual')
        }
        for ($i = 0; $i -lt $count; $i++) {
            $items["source$i"] = Make-Profile $sourceId "original$i"
            $items["windows$i"] = Make-Profile $windowsId "original$i"
        }
        Write-Preferences $items
        Reset-Calls
        & $scriptPath -SyncAll
        Assert ($global:uploads.Count -eq 1) 'Expected one upload.'
        Assert ($global:uploads[0].profiles.Count -eq $count) 'Wrong profile count.'
        Assert (@($global:uploads[0].profiles | Where-Object { $_.source_key -notlike 'flutter.config_source*' }).Count -eq 0) 'Wrong source.'
        Assert ($global:sshCalls.Count -eq 2) 'Expected import and cleanup.'
    }

    $items = @{ source = (Make-Profile $sourceId 'original'); windows = (Make-Profile $windowsId 'same') }
    Write-Preferences $items
    Reset-Calls
    $global:answers = @('1', 'y')
    & $scriptPath
    Assert ($global:uploads.Count -eq 1 -and $global:sshCalls.Count -eq 2) 'Interactive switch failed.'
    Assert ($global:messages -contains '[1] original') 'Interactive source list is wrong.'
    Assert (-not ($global:messages -contains '[2] same')) 'Windows profile listed.'

    Expect-Refusal $items $false
    Expect-Refusal @{ windows = (Make-Profile $windowsId 'same') }
    Expect-Refusal @{ source = (Make-Profile $sourceId 'original' '{broken') }
    Expect-Refusal @{ source = (Make-Profile $sourceId ' ') }
    Expect-Refusal @{ source = '{"subscriptionId":"7dd1bdb4162845ce9874c37fd88b9427","remarks":"original","isEncoded":true,"xrayFullConfig":"encoded"}' }
    Expect-Refusal @{ source = (Make-Profile $sourceId 'original'); broken = '{broken' }
    Write-Preferences $items
    [System.IO.File]::WriteAllText($preferences, '{broken')
    Reset-Calls
    $failed = $false
    try { & $scriptPath -SyncAll } catch { $failed = $true }
    Assert ($failed -and $global:uploads.Count -eq 0 -and $global:sshCalls.Count -eq 0) 'Invalid file was sent.'
    'VPN source tests passed.'
}
finally {
    $env:APPDATA = $oldAppData
    $env:TEMP = $oldTemp
    Remove-Item -LiteralPath $testRoot -Recurse -Force -ErrorAction SilentlyContinue
}
