[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateRange(1,2147483647)][int]$Persona,
    [string]$BrowserCli = (Join-Path $env:LOCALAPPDATA 'Programs/SielentBrowser-1.3.0/sielent.exe')
)
$ErrorActionPreference = 'Stop'
$uri = $null
if (-not [Uri]::TryCreate($env:ORBIT_ORIGIN, [UriKind]::Absolute, [ref]$uri) -or
    $uri.Scheme -ne 'https' -or $uri.UserInfo -or $uri.AbsolutePath -ne '/' -or $uri.Query -or $uri.Fragment) {
    throw 'Set ORBIT_ORIGIN to the HTTPS origin of your ORBIT installation.'
}
if (-not (Test-Path -LiteralPath $BrowserCli -PathType Leaf)) {
    throw 'Install SIELENT Browser or pass -BrowserCli to point to its portable CLI.'
}
$record = & (Join-Path $PSScriptRoot 'orbit.ps1') persona $Persona
if ($LASTEXITCODE -ne 0) { throw 'Could not verify persona binding with ORBIT.' }
$workspace = ($record -join [Environment]::NewLine) | ConvertFrom-Json
$registered = @($workspace.personas | Where-Object { $_.id -eq $Persona })
if ($registered.Count -ne 1 -or -not $registered[0].browser_id) {
    throw 'Link a SIELENT Browser persona in ORBIT before opening it.'
}
$id = ([Guid]$registered[0].browser_id).ToString('N')
$all = & $BrowserCli persona list
if ($LASTEXITCODE -ne 0) { throw 'Could not read local SIELENT Browser personas.' }
$local = @($all | ConvertFrom-Json | Where-Object { $_.id -ceq $id })
if ($local.Count -ne 1) { throw 'The bound persona is missing from this Windows installation.' }
$origin = $uri.GetLeftPart([UriPartial]::Authority)
& $BrowserCli browser launch --persona $id --control false --url "$origin/p/$Persona"
exit $LASTEXITCODE
