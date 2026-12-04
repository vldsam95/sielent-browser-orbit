# Installed next to orbit.py. The credential is encrypted for this Windows user.
$ErrorActionPreference = 'Stop'
if (-not $env:ORBIT_ORIGIN) { throw 'Set ORBIT_ORIGIN to the HTTPS endpoint of your ORBIT server.' }
$protectedFile = Join-Path $PSScriptRoot 'coordinator.dpapi'
if (!(Test-Path -LiteralPath $protectedFile)) { throw 'The local coordinator is not enrolled.' }
$secret = Get-Content -LiteralPath $protectedFile -Raw | ConvertTo-SecureString
$previous = [Environment]::GetEnvironmentVariable('ORBIT_AGENT_KEY', 'Process')
$previousOrigin = [Environment]::GetEnvironmentVariable('ORBIT_PINNED_ORIGIN', 'Process')
$previousEncoding = [Environment]::GetEnvironmentVariable('PYTHONUTF8', 'Process')
$OutputEncoding = [Text.UTF8Encoding]::new($false)
try {
    $env:PYTHONUTF8 = '1'
    $env:ORBIT_PINNED_ORIGIN = $env:ORBIT_ORIGIN.TrimEnd('/')
    $env:ORBIT_AGENT_KEY = [System.Net.NetworkCredential]::new('', $secret).Password
    $cli = Join-Path $PSScriptRoot 'orbit.py'
    $python = Join-Path (Split-Path -Parent $PSScriptRoot) 'Runtime\Python\python.exe'
    if (!(Test-Path -LiteralPath $python -PathType Leaf)) { $python = (Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source }
    if ($MyInvocation.ExpectingInput) { $input | & $python -X utf8 $cli @args }
    else { & $python -X utf8 $cli @args }
    $result = $LASTEXITCODE
} finally {
    [Environment]::SetEnvironmentVariable('ORBIT_AGENT_KEY', $previous, 'Process')
    [Environment]::SetEnvironmentVariable('ORBIT_PINNED_ORIGIN', $previousOrigin, 'Process')
    [Environment]::SetEnvironmentVariable('PYTHONUTF8', $previousEncoding, 'Process')
    $secret.Dispose()
}
exit $result
