param([string] $Python = "python")
$ErrorActionPreference = "Stop"
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$dist = Join-Path $root "dist"
$build = Join-Path $root "build"
$bundle = Join-Path $dist "SielentBrowser"
$archive = Join-Path $dist "SIELENT-BROWSER-windows-x64.zip"
Push-Location -LiteralPath $root
try {
    & $Python -c "import struct,sys; assert sys.platform=='win32' and struct.calcsize('P')==8 and sys.version_info[:2]==(3,12), 'Use 64-bit Windows Python 3.12'"
    if ($LASTEXITCODE -ne 0) { throw "Unsupported build interpreter." }
    & (Join-Path $PSScriptRoot "build-native.ps1")
    & $Python -m PyInstaller --noconfirm --distpath $dist --workpath $build (Join-Path $PSScriptRoot "SielentBrowser.spec")
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
    Copy-Item -LiteralPath (Join-Path $root "LICENSE") -Destination $bundle -Force
    Copy-Item -LiteralPath (Join-Path $root "README.md") -Destination $bundle -Force
    Copy-Item -LiteralPath (Join-Path $root "docs") -Destination $bundle -Recurse -Force
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot "install.ps1") -Destination $bundle -Force
    & $Python -c "import sys,shutil; shutil.make_archive(sys.argv[1],'zip',sys.argv[2],'SielentBrowser')" ($archive -replace '\.zip$','') $dist
    if ($LASTEXITCODE -ne 0) { throw "Could not create the portable archive." }
    Get-FileHash -LiteralPath $archive -Algorithm SHA256 | Select-Object Path, Hash
} finally {
    Pop-Location
}
