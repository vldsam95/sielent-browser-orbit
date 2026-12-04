param([string] $Bundle = $PSScriptRoot, [switch] $NoShortcuts)
$ErrorActionPreference = "Stop"
$bundlePath = (Resolve-Path -LiteralPath $Bundle).Path
$programs = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA "Programs"))
$install = Join-Path $programs "SielentBrowser-1.3.0"
$stage = Join-Path $programs ("SielentBrowser.stage-" + [guid]::NewGuid().ToString("N"))
$backup = Join-Path $programs ("SielentBrowser.previous-" + [guid]::NewGuid().ToString("N"))
foreach ($file in @("SielentBrowser.exe", "sielent.exe", "_internal/python312.dll", "_internal/sielent/native/SielentTabs.exe", "LICENSE")) {
    if (-not (Test-Path -LiteralPath (Join-Path $bundlePath $file) -PathType Leaf)) {
        throw "Choose the complete SielentBrowser bundle. Missing $file."
    }
}
if ($bundlePath -ne $install) {
    [IO.Directory]::CreateDirectory($programs) | Out-Null
    if (Test-Path -LiteralPath $install) {
        if (-not (Test-Path -LiteralPath (Join-Path $install "SielentBrowser.exe") -PathType Leaf)) {
            throw "The installation folder is occupied by another application: $install"
        }
        $busy = @(Get-Process -Name SielentBrowser,sielent -ErrorAction SilentlyContinue |
            Where-Object { $_.Path -and (Split-Path -Parent $_.Path) -eq $install })
        if ($busy.Count) { throw "Close the installed SIELENT dashboard, sidebar and CLI, then retry." }
    }
    [IO.Directory]::CreateDirectory($stage) | Out-Null
    Get-ChildItem -LiteralPath $bundlePath -Force | Copy-Item -Destination $stage -Recurse
    # Both directory renames are between direct children of the local Programs folder.
    foreach ($path in @($stage, $install, $backup)) {
        if ([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($path)) -ne $programs) {
            throw "Unexpected install path: $path"
        }
    }
    if (Test-Path -LiteralPath $install) { Move-Item -LiteralPath $install -Destination $backup }
    try { Move-Item -LiteralPath $stage -Destination $install }
    catch {
        if (Test-Path -LiteralPath $backup) { Move-Item -LiteralPath $backup -Destination $install }
        throw
    }
    if (Test-Path -LiteralPath $backup) { Write-Output "Previous version retained at $backup" }
}
Write-Output "Installed: $install"
if (-not $NoShortcuts) {
    $linkPath = Join-Path ([Environment]::GetFolderPath("Desktop")) "SIELENT BROWSER.lnk"
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut($linkPath)
    $link.TargetPath = Join-Path $install "SielentBrowser.exe"
    $link.WorkingDirectory = $install
    $link.IconLocation = (Join-Path $install "SielentBrowser.exe") + ",0"
    $link.Description = "Open the local SIELENT BROWSER persona workspace"
    $link.Save()
    $googlePath = Join-Path ([Environment]::GetFolderPath("Desktop")) "SIELENT - Google.lnk"
    $google = (New-Object -ComObject WScript.Shell).CreateShortcut($googlePath)
    $google.TargetPath = $link.TargetPath
    $google.Arguments = "google"
    $google.WorkingDirectory = $install
    $google.IconLocation = $link.IconLocation
    $google.Description = "Open Google in a standalone browser for a selected persona"
    $google.Save()
    Write-Output "Desktop shortcut: $linkPath"
}
