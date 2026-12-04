$ErrorActionPreference = "Stop"
$native = Join-Path $PSScriptRoot "..\sielent\native"
$framework = Join-Path $env:SystemRoot "Microsoft.NET\Framework64\v4.0.30319"
$csc = Join-Path $framework "csc.exe"
if (-not (Test-Path -LiteralPath $csc)) {
    throw "The Windows .NET Framework 4.x C# compiler is required to build the native tab adapter."
}
$refs = @("WPF\WindowsBase.dll", "WPF\UIAutomationClient.dll", "WPF\UIAutomationTypes.dll", "System.Web.Extensions.dll") |
    ForEach-Object { "/reference:" + (Join-Path $framework $_) }
& $csc /nologo /target:exe /platform:x64 /optimize+ $refs ("/out:" + (Join-Path $native "SielentTabs.exe")) (Join-Path $native "SielentTabs.cs")
if ($LASTEXITCODE -ne 0) { throw "Could not build SielentTabs.exe" }
