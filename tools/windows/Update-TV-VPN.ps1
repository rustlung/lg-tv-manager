param([switch]$SyncAll)
$ErrorActionPreference = 'Stop'
$Server = 'rustlung@192.168.0.129'
$RemoteDir = '~/services/tv-vpn'
$SourceSubscriptionId = '7dd1bdb4162845ce9874c37fd88b9427'
$Preferences = Join-Path $env:APPDATA 'v2RayTun.net\v2RayTun\shared_preferences.json'

function Convert-ToTvXrayConfig($raw) {
    $xray = $raw | ConvertFrom-Json
    if (-not $xray.inbounds) { throw 'Profile has no inbounds.' }
    $inbounds = @($xray.inbounds | Where-Object { $_.tag -ne 'tv-transparent' })
    $protocols = @($inbounds | ForEach-Object { $_.protocol })
    if ('socks' -notin $protocols -or 'http' -notin $protocols) {
        throw 'Profile requires SOCKS and HTTP inbounds.'
    }
    foreach ($inbound in $inbounds) {
        $inbound | Add-Member -NotePropertyName listen -NotePropertyValue '127.0.0.1' -Force
        switch ($inbound.protocol) {
            'socks' { $inbound | Add-Member -NotePropertyName port -NotePropertyValue 18088 -Force }
            'http' { $inbound | Add-Member -NotePropertyName port -NotePropertyValue 18089 -Force }
        }
    }
    $xray.inbounds = @($inbounds) + @(@{
        tag = 'tv-transparent'; listen = '192.168.0.129'; port = 18090
        protocol = 'dokodemo-door'
        settings = @{ network = 'tcp'; followRedirect = $true }
        streamSettings = @{ sockopt = @{ tproxy = 'redirect' } }
        sniffing = @{ enabled = $true; destOverride = @('http', 'tls') }
    })
    return $xray
}

if (-not (Test-Path -LiteralPath $Preferences)) { throw 'v2RayTun configuration file not found.' }
try {
    $data = Get-Content -LiteralPath $Preferences -Raw -Encoding UTF8 | ConvertFrom-Json
}
catch { throw 'Cannot read v2RayTun configuration file.' }
if ($null -eq $data -or $null -eq $data.PSObject.Properties["flutter.sub_$SourceSubscriptionId"]) {
    throw 'Source VPN subscription not found.'
}
$profiles = @(
    foreach ($property in $data.PSObject.Properties) {
        if ($property.Name -like 'flutter.config_*') {
            try {
                $item = $property.Value | ConvertFrom-Json
            }
            catch { throw 'Cannot determine VPN profile subscription.' }
            if ($null -eq $item) {
                throw 'Cannot determine VPN profile subscription.'
            }
            if ($item.subscriptionId -cne $SourceSubscriptionId) { continue }
            if ($item.xrayFullConfig -isnot [string] -or
                [string]::IsNullOrWhiteSpace($item.xrayFullConfig) -or
                $item.isEncoded -ne $false -or
                $item.remarks -isnot [string] -or
                [string]::IsNullOrWhiteSpace($item.remarks)) {
                throw 'Source VPN profile is incomplete.'
            }
            try { $config = Convert-ToTvXrayConfig $item.xrayFullConfig }
            catch { throw 'Cannot convert source VPN profile.' }
            [pscustomobject]@{ SourceKey = $property.Name; Name = $item.remarks; Config = $config }
        }
    }
)
if ($profiles.Count -eq 0) { throw 'Source VPN subscription has no profiles.' }

$temp = Join-Path $env:TEMP ('tv-vpn-' + [guid]::NewGuid().ToString('N') + '.json')
try {
    if ($SyncAll) {
        $uploadId = [guid]::NewGuid().ToString('N')
        $payload = @{ format = 1; profiles = @(
            foreach ($profile in $profiles) {
                @{ source_key = $profile.SourceKey; name = $profile.Name; config = $profile.Config }
            }
        ) }
        [System.IO.File]::WriteAllText($temp, ($payload | ConvertTo-Json -Depth 100),
            [System.Text.UTF8Encoding]::new($false))
        scp $temp "${Server}:${RemoteDir}/profile-incoming/${uploadId}.json"
        if ($LASTEXITCODE -ne 0) { throw 'Profile upload failed.' }
        # Upload ID is locally generated hex, never user supplied shell text.
        ssh $Server "~/services/tv-vpn/.profile-venv/bin/python -m lg_tv_manager.vpn_store $uploadId"
        if ($LASTEXITCODE -ne 0) { throw 'Profile import failed.' }
        Write-Host "Synchronized $($profiles.Count) profiles. Active VPN unchanged."
        return
    }

    Write-Host '=== TV VPN Gateway ==='
    for ($i = 0; $i -lt $profiles.Count; $i++) {
        Write-Host ('[{0}] {1}' -f ($i + 1), $profiles[$i].Name)
    }
    Write-Host '[0] Exit'
    $choice = Read-Host 'Select VPN server'
    $index = 0
    if (-not [int]::TryParse($choice, [ref]$index) -or $index -lt 0 -or $index -gt $profiles.Count) {
        throw 'Invalid selection.'
    }
    if ($index -eq 0) { return }
    $profile = $profiles[$index - 1]
    Write-Host "Selected: $($profile.Name)"
    if ((Read-Host 'Apply configuration? [y/N]') -ne 'y') { return }
    [System.IO.File]::WriteAllText($temp, ($profile.Config | ConvertTo-Json -Depth 100),
        [System.Text.UTF8Encoding]::new($false))
    $switchId = [guid]::NewGuid().ToString('N')
    scp $temp "${Server}:${RemoteDir}/profile-incoming/switch-${switchId}.json"
    if ($LASTEXITCODE -ne 0) { throw 'Configuration upload failed.' }
    ssh $Server "bash ~/services/tv-vpn/update-config.sh upload $switchId"
    if ($LASTEXITCODE -ne 0) { throw 'VPN update failed. Check rollback result above.' }
    Write-Host 'VPN updated successfully!'
}
finally {
    Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue
    if ($SyncAll -and $uploadId) {
        ssh $Server "rm -f -- ~/services/tv-vpn/profile-incoming/${uploadId}.json" | Out-Null
    }
    if (-not $SyncAll -and $switchId) {
        ssh $Server "rm -f -- ~/services/tv-vpn/profile-incoming/switch-${switchId}.json" | Out-Null
    }
}
