$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    & (Join-Path $PSScriptRoot 'kit/.aidev/tools/python.ps1') -B -m unittest discover -s tests -v @args
    exit $LASTEXITCODE
} finally {
    Pop-Location
}
