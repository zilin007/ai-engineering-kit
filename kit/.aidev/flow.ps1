$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'tools/python.ps1') -B (Join-Path $PSScriptRoot 'flow.py') @args
exit $LASTEXITCODE
