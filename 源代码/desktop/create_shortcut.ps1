# Create a friendly Windows shortcut with the custom icon for the portable app.
# Pure ASCII source so Windows PowerShell 5.1 reads it correctly without a BOM.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$dist = Join-Path $root "dist\llama-ccp-win32-arm64"
$icon = Join-Path $root "desktop\assets\icon.ico"
$appDir = Join-Path $dist "resources\app"
if (-not (Test-Path -LiteralPath $appDir)) { throw "Packaged app not found: $appDir (run node desktop\build.mjs first)" }
# Prefer the already-installed Electron runtime beside this workspace (same 45.8.2
# ARM64 build) and fall back to the complete runtime inside dist. Note: the first
# launch from Explorer may show Windows SmartScreen because the runtime is unsigned;
# choose "More info -> Run anyway", or launch from a terminal via start-desktop.cmd.
$trusted = Get-ChildItem -LiteralPath (Split-Path $root -Parent) -Directory -Filter "Alice*" -ErrorAction SilentlyContinue |
  ForEach-Object { Join-Path $_.FullName "node_modules\electron\dist\electron.exe" } |
  Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if ($trusted) {
  $exe = $trusted
  $arguments = '"' + $appDir + '"'
  $workDir = $root
} else {
  $exe = Join-Path $dist "electron.exe"
  $arguments = '"resources\app"'
  $workDir = $dist
  if (-not (Test-Path -LiteralPath $exe)) { throw "Electron runtime not found: $exe" }
}
$shortcutName = "Spinning Mist.lnk"
$shortcutPath = Join-Path $root $shortcutName
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $exe
$shortcut.Arguments = $arguments
$shortcut.WorkingDirectory = $workDir
$shortcut.IconLocation = "$icon,0"
$shortcut.Description = "Spinning Mist (llama-ccp) - local novel workbench"
$shortcut.Save()
Write-Host "Shortcut created: $shortcutPath -> $exe"
