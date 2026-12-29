$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'kit/.aidev/tools/python.ps1') -B (Join-Path $PSScriptRoot 'upgrade.py') @args
exit $LASTEXITCODE
